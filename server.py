#!/usr/bin/env python3
"""Local-only SCOUT dashboard. Nothing is published to the network."""
import json
import os
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime,timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from collector import read_json,youtube_key,ROOT,DEFAULT_CONFIG

HOST='127.0.0.1'
PORT=int(os.environ.get('SCOUT_PORT','8765'))
_job={'running':False,'status':'idle','started_at':None,'finished_at':None,'error':None}
_job_lock=threading.Lock()

def run_sync():
  global _job
  with _job_lock:
    _job.update({'running':True,'status':'running','started_at':datetime.now(timezone.utc).isoformat(),'error':None})
  try:
    p=subprocess.run([sys.executable,str(ROOT/'collector.py')],cwd=ROOT,capture_output=True,text=True,timeout=1200)
    with _job_lock:
      _job.update({'status':'completed' if p.returncode==0 else 'error','error':None if p.returncode==0 else (p.stderr or p.stdout)[-1000:]})
  except Exception as e:
    with _job_lock:_job.update({'status':'error','error':str(e)[:400]})
  finally:
    with _job_lock:_job.update({'running':False,'finished_at':datetime.now(timezone.utc).isoformat()})

class Handler(SimpleHTTPRequestHandler):
  def __init__(self,*args,**kwargs):super().__init__(*args,directory=str(ROOT),**kwargs)
  def end_headers(self):
    self.send_header('X-Content-Type-Options','nosniff')
    self.send_header('Referrer-Policy','no-referrer')
    self.send_header('Cache-Control','no-store')
    super().end_headers()
  def json_response(self,status,payload):
    raw=json.dumps(payload,ensure_ascii=False).encode('utf-8')
    self.send_response(status)
    self.send_header('Content-Type','application/json; charset=utf-8')
    self.send_header('Content-Length',str(len(raw)))
    self.end_headers()
    self.wfile.write(raw)
  def valid_host(self):
    return self.headers.get('Host','') in (f'127.0.0.1:{PORT}',f'localhost:{PORT}')
  def do_GET(self):
    if not self.valid_host():return self.json_response(403,{'error':'Unrecognized local host'})
    path=urlsplit(self.path).path
    if path=='/api/status':
      state=read_json(ROOT/'data'/'state.json',{})
      with _job_lock:job=dict(_job)
      return self.json_response(200,{'job':job,'app_version':'3.0-distribution','last_scan':state.get('updated_at'),
        'has_personal_youtube_key':bool(youtube_key()),
        'country_catalog_total':len(read_json(ROOT/'countries.json',[])),
        'mode':'YouTube + public Trends (when enabled)' if youtube_key() else 'Public Trends only; video statistics unavailable without personal key'})
    if path=='/api/state':return self.json_response(200,read_json(ROOT/'data'/'state.json',{}))
    if path=='/api/config':
      conf=dict(DEFAULT_CONFIG);conf.update(read_json(ROOT/'config.json',{}))
      conf.pop('invidious_instance',None) # do not display private instance choices
      return self.json_response(200,conf)
    return super().do_GET()
  def do_POST(self):
    if not self.valid_host():return self.json_response(403,{'error':'Unrecognized local host'})
    origin=self.headers.get('Origin','')
    if origin not in (f'http://127.0.0.1:{PORT}',f'http://localhost:{PORT}'):
      return self.json_response(403,{'error':'Only same-origin browser actions are allowed'})
    if self.headers.get('Content-Type','').split(';')[0]!='application/json':
      return self.json_response(415,{'error':'Expected JSON request'})
    if urlsplit(self.path).path!='/api/sync':return self.json_response(404,{'error':'Unknown API route'})
    with _job_lock:
      if _job['running']:return self.json_response(409,{'error':'Scan already in progress'})
      _job['running']=True
    threading.Thread(target=run_sync,daemon=True).start()
    return self.json_response(202,{'status':'started','message':'Local scanner launched. Check /api/status.'})
  def log_message(self,fmt,*args):sys.stdout.write('[SCOUT] '+fmt%args+'\n')

if __name__=='__main__':
  try:server=ThreadingHTTPServer((HOST,PORT),Handler)
  except OSError as e:sys.exit(f'Cannot start {HOST}:{PORT}: {e}')
  print(f'SCOUT Global Radar on http://{HOST}:{PORT} (Mac-local only)')
  if not os.environ.get('SCOUT_NO_BROWSER'):
    threading.Timer(0.5,lambda:webbrowser.open(f'http://{HOST}:{PORT}')).start()
  try:server.serve_forever()
  except KeyboardInterrupt:pass
  finally:server.server_close()
