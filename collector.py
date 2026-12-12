#!/usr/bin/env python3
"""SCOUT Global Radar v2: official regional YouTube charts (optional personal API key)
+ public Google Trends RSS by geo. No paid services, accounts, or packages needed.
Every country signal is stamped with its *actual* source and market.
"""
import argparse
import fcntl
import concurrent.futures
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR=ROOT/'data'
STATE_FILE=DATA_DIR/'state.json'
BOOTSTRAP=DATA_DIR/'bootstrap.js'
CONFIG_FILE=ROOT/'config.json'
COUNTRIES_FILE=ROOT/'countries.json'
KEY_FILE=Path.home()/'.scout_global'/'youtube_api_key'
TRENDS_NS='{https://trends.google.com/trending/rss}'
USER_AGENT='SCOUT-LocalTrendRadar/2.0 (personal regional research)' 

DEFAULT_CONFIG={
  'public_trends':True,
  'youtube_enabled':True,
  'youtube_chart':True,
  'youtube_search':True,
  'max_public_countries_per_run':80,
  'max_youtube_countries_per_run':0,
  'max_youtube_search_countries_per_run':30,
  'youtube_results_per_country':30,
  'request_delay_seconds':0.12,
  'preferred_countries':['US','VN','JP','KR','BR','ID','IN','TH','PH','GB','DE','FR','ES','TR','MX','CA','AU','SA','AE','NG','ZA','EG','AR','CO','PK','BD','MY','SG','TW','PL'],
  'invidious_instance':'',
  'invidious_enabled':False,
  'max_invidious_countries_per_run':30
}
GAMES=['roblox','minecraft','fortnite','free fire','pubg','bgmi','mobile legends','mlbb','brawl stars','clash royale','clash of clans','subway surfers','pokemon','pokémon','genshin','honkai','fnaf','five nights at freddy','among us','valorant','league of legends','lol worlds','esports','e-sports','gta','grand theft auto','call of duty','dota','counter strike','cs2','steam deck','nintendo','playstation','xbox','gameplay','videogame','video game','game streamer','streamer','streaming game','gaming','game jam','mobile game','game thủ','trò chơi','game online','trò chơi điện tử','เกม','เกมมือถือ','เกมมิ่ง','ゲーム','ゲーマー','実況','ゲーム実況','ゲーム配信','手游','游戏','游戏主播','电竞','電競','遊戲','игра','игры','стример','киберспорт','게임','게임방송','e스포츠','모바일게임','jogos','jogo','jogador','juegos','juego','videojuegos','streamers','jeu vidéo','jeux vidéo','videospiele','videogioco','gameplay','bermain game','permainan','lanzamiento videojuego','ألعاب','العاب','ألعاب فيديو','الستريمر','ستريمر','الألعاب الإلكترونية','गेमिंग','गेमप्ले','वीडियो गेम','গেমিং','গেমপ্লে','oyun yayıncısı','oyun videoları','videogiochi','jogos eletrônicos','gry komputerowe','gier','геймер','стримера','משחקי מחשב','גיימינג','بازی ویدیویی','بازی رایانه ای']
GAME_LABELS=[('Roblox',['roblox']),('Minecraft',['minecraft']),('Free Fire',['free fire']),('Fortnite',['fortnite']),('PUBG / BGMI',['pubg','bgmi']),('Mobile Legends',['mobile legends','mlbb']),('Brawl Stars',['brawl stars']),('Clash Royale',['clash royale']),('Valorant',['valorant']),('GTA',['gta','grand theft auto']),('Pokémon',['pokemon','pokémon']),('Call of Duty',['call of duty','cod']),('Genshin Impact',['genshin']),('Among Us',['among us']),('League of Legends',['league of legends','lol worlds'])]
REACTION_TOKENS=['reaction','reacts','reacting','rage','screaming','shocked','omg','facecam','streamer','実況','リアクション','реакция','반응','reação','reaksi','reaccion','реагирует','reagindo','khóc thét','hoảng hốt']
COMEDY_TOKENS=['funny','comedy','meme','troll','prank','hilarious','fails','fail','ضحك','gracioso','humor','hài','komedi','engraçado','웃긴']
CHALLENGE_TOKENS=['challenge','speedrun','world record','noob vs','pro vs','impossible','thử thách','전설','挑战','挑戦','desafio','desafío','задание']


def read_json(path, default):
  try:return json.loads(Path(path).read_text(encoding='utf-8'))
  except (FileNotFoundError,ValueError):return default


def atomic_text(path,text):
  path.parent.mkdir(parents=True,exist_ok=True)
  fd,tmp=tempfile.mkstemp(prefix='scout-',suffix='.tmp',dir=str(path.parent))
  try:
    with os.fdopen(fd,'w',encoding='utf-8') as f:f.write(text)
    os.replace(tmp,path)
  finally:
    if os.path.exists(tmp):os.unlink(tmp)


def save_json(path,obj):atomic_text(path,json.dumps(obj,ensure_ascii=False,separators=(',',':'))+'\n')


def now_iso():return datetime.now(timezone.utc).isoformat(timespec='seconds')


def date_parse(raw):
  if not raw:return None
  try:return datetime.fromisoformat(str(raw).replace('Z','+00:00')).astimezone(timezone.utc)
  except (TypeError,ValueError):
    try:
      from email.utils import parsedate_to_datetime
      return parsedate_to_datetime(str(raw)).astimezone(timezone.utc)
    except (TypeError,ValueError):return None


def sec_age(iso):
  dt=date_parse(iso)
  return max(0,(datetime.now(timezone.utc)-dt).total_seconds()) if dt else None


def parse_int(value):
  try:return int(value)
  except (ValueError,TypeError):return None


def normalize_title(v):return re.sub(r'\s+',' ',str(v or '')).strip()


def classification(title):
  t=title.casefold()
  if any(k in t for k in REACTION_TOKENS):return 'Reaction'
  if any(k in t for k in COMEDY_TOKENS):return 'Comedy'
  if any(k in t for k in CHALLENGE_TOKENS):return 'Challenge'
  if any(k in t for k in ['satisfying','asmr','perfect','oddly satisfying','đã mắt']):return 'Satisfying'
  return 'Gameplay / Other'


def game_name(title):
  t=title.casefold()
  for n,tokens in GAME_LABELS:
    if any(token in t for token in tokens):return n
  return 'Gaming / other'


def gaming_signal(title):return any(token in title.casefold() for token in GAMES)


def iso_duration(raw):
  m=re.fullmatch(r'P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?',raw or '')
  if not m:return None
  d,h,mi,s=(int(v or 0) for v in m.groups())
  return d*86400+h*3600+mi*60+s


def get_url(url,accept='application/json',timeout=12):
  request=urllib.request.Request(url,headers={'User-Agent':USER_AGENT,'Accept':accept})
  with urllib.request.urlopen(request,timeout=timeout) as r:
    if r.status!=200:raise ValueError('HTTP '+str(r.status))
    return r.read(3_000_000)


def get_json(url):return json.loads(get_url(url).decode('utf-8'))


def api_url(resource,params,key):
  params=dict(params)
  params['key']=key
  return 'https://www.googleapis.com/youtube/v3/'+resource+'?'+urllib.parse.urlencode(params)


def youtube_key():
  env=os.environ.get('SCOUT_YOUTUBE_API_KEY','').strip()
  if env:return env
  try:return KEY_FILE.read_text(encoding='utf-8').strip()
  except OSError:return ''


def country_catalog():return read_json(COUNTRIES_FILE,[])


def round_robin(all_codes,limit,run_id,preferred=()):
  codes=list(dict.fromkeys(all_codes))
  if not codes:return []
  if not limit or limit>=len(codes):return codes
  preferred=[c for c in preferred if c in codes]
  reserved=preferred[:min(len(preferred), max(0,limit//3))]
  remaining=[c for c in codes if c not in reserved]
  slots=max(0,limit-len(reserved))
  offset=(run_id*slots)%len(remaining) if remaining else 0
  rotating=(remaining[offset:]+remaining[:offset])[:slots]
  return reserved+rotating


def parse_google_trends_rss(xml_bytes, country):
  root=ET.fromstring(xml_bytes)
  signals=[]
  for item in root.findall('.//item'):
    title=normalize_title(item.findtext('title'))
    if not title or not gaming_signal(title):continue
    published=item.findtext('pubDate')
    d=date_parse(published)
    published_at=d.isoformat(timespec='seconds') if d else None
    approx=item.findtext(TRENDS_NS+'approx_traffic')
    if approx is None:
      approx=next((x.text for x in item.iter() if x.tag.endswith('approx_traffic')),'')
    news=[]
    for n in item:
      if not n.tag.endswith('news_item'):continue
      story={}
      for el in n:
        if el.tag.endswith('news_item_title'):story['title']=el.text or ''
        if el.tag.endswith('news_item_url'):story['url']=el.text or ''
      if story.get('title'):news.append(story)
    identity=hashlib.sha256((country+'|'+title.casefold()).encode('utf-8')).hexdigest()[:16]
    signals.append({'id':'gt-'+identity,'source':'Google Trends RSS','country':country,'title':title,'approx_traffic':approx or '',
      'published_at':published_at,'game':game_name(title),'kind':'Search surge (not a video)',
      'youtube_search':'https://www.youtube.com/results?'+urllib.parse.urlencode({'search_query':title+' gaming shorts'}),
      'google_url':'https://trends.google.com/trending?'+urllib.parse.urlencode({'geo':country}),
      'news':news[:3]})
  return signals


def fetch_google_trends(country):
  url='https://trends.google.com/trending/rss?'+urllib.parse.urlencode({'geo':country})
  raw=get_url(url,accept='application/rss+xml,application/xml,text/xml')
  return parse_google_trends_rss(raw,country)


def parse_youtube_video(row,country,rank,source='YouTube regional chart'):
  vid=row.get('id')
  if isinstance(vid,dict):vid=vid.get('videoId')
  if not isinstance(vid,str) or not re.fullmatch('[A-Za-z0-9_-]{11}',vid):return None
  snippet=row.get('snippet') or {}
  stats=row.get('statistics') or {}
  info=row.get('contentDetails') or {}
  title=normalize_title(snippet.get('title'))
  if not title:return None
  thumbnails=snippet.get('thumbnails') or {}
  thumb=((thumbnails.get('high') or thumbnails.get('medium') or thumbnails.get('default') or {}).get('url') or f'https://i.ytimg.com/vi/{vid}/hqdefault.jpg')
  dur=iso_duration(info.get('duration'))
  return {'id':'yt-'+vid,'video_id':vid,'url':'https://www.youtube.com/watch?v='+vid,
   'title':title,'creator':snippet.get('channelTitle') or 'Unknown channel','creator_id':snippet.get('channelId') or '',
   'published_at':snippet.get('publishedAt'),'thumbnail':thumb,'description':(snippet.get('description') or '')[:300],
   'views_global':parse_int(stats.get('viewCount')),'likes_global':parse_int(stats.get('likeCount')),
   'comments_global':parse_int(stats.get('commentCount')),'duration_seconds':dur,
   'short_length_candidate': bool(dur is not None and dur<=180),
   'format':classification(title),'game':game_name(title),
   'human_presence':'Not verified from metadata',
   'markets':[country],'market_ranks':{country:rank if source=='YouTube regional chart' else None},
   'sources':[source],'source_type':'video','platform':'YouTube','is_live':False}


def merge_video(saved,video):
  key=video['id']
  if key not in saved:
    saved[key]=video;return
  old=saved[key]
  # Keep the most recently obtained public global stats; merge independent countries.
  for k in ['title','thumbnail','creator','creator_id','views_global','likes_global','comments_global','duration_seconds','description','published_at','short_length_candidate','format','game']:
    if video.get(k) is not None:old[k]=video[k]
  old['markets']=sorted(set(old.get('markets',[])+video.get('markets',[])))
  for region,rank in video.get('market_ranks',{}).items():
    prev=old.get('market_ranks',{}).get(region)
    if rank is not None and (prev is None or rank<prev):old.setdefault('market_ranks',{})[region]=rank
    elif region not in old.get('market_ranks',{}):old.setdefault('market_ranks',{})[region]=rank
  old['sources']=sorted(set(old.get('sources',[])+video.get('sources',[])))


def fetch_youtube_regions(key):
  payload=get_json(api_url('i18nRegions',{'part':'snippet'},key))
  return {row.get('id') for row in payload.get('items',[]) if isinstance(row.get('id'),str)}


def fetch_youtube_chart(code,key,maxresults=30):
  p={'part':'snippet,statistics,contentDetails','chart':'mostPopular','regionCode':code,'videoCategoryId':'20','maxResults':str(max(1,min(50,int(maxresults))))}
  payload=get_json(api_url('videos',p,key))
  return [x for rank,row in enumerate(payload.get('items',[]),1) if (x:=parse_youtube_video(row,code,rank))]


def youtube_search_query(code):
  localized={'JP':'ゲーム実況 リアクション','KR':'게임 스트리머 반응','CN':'游戏 主播 反应',
    'TW':'遊戲 實況 精華','HK':'遊戲 實況 精華','VN':'game streamer reaction hài',
    'TH':'เกม streamer reaction','ID':'game lucu streamer','MY':'mobile gaming streamer reaction',
    'BR':'jogos reação streamer','MX':'juegos streamer reacción','ES':'videojuegos streamer reacción',
    'FR':'jeux vidéo réaction streamer','DE':'Gaming Streamer Reaktion','RU':'игры стример реакция',
    'IN':'gaming reaction shorts india','TR':'oyun yayıncı tepki','PH':'mobile game funny streamer',
    'SA':'ستريمر العاب ردة فعل','PK':'gaming streamer reaction pakistan','BD':'গেমিং স্ট্রিমার',
    'PL':'gry streamer reakcja','IT':'videogiochi streamer reazione','UA':'ігри стрімер реакція'}
  if code in localized:return localized[code]
  sets=[('videojuegos streamer reacción',{'AR','CO','CL','PE','VE','UY','PY','BO','EC','DO','CR','GT','HN','NI','PA','SV','CU','PR'}),
    ('jogos streamer reação',{'PT','AO','MZ','CV'}),
    ('jeux vidéo streamer réaction',{'BE','CH','SN','CI','CM','CD','TN','DZ','MA'}),
    ('ستريمر ألعاب رد فعل',{'AE','EG','IQ','KW','QA','OM','BH','JO','LB','YE','LY','SD'}),
    ('игры стример реакция',{'BY','KZ','KG','UZ','TJ','MD'}),
    ('game stream reaction',{'NG','GH','ZA','KE','UG','TZ','ZM','ZW','RW'}),
    ('gaming streamer reaction shorts',{'US','GB','CA','AU','NZ','IE','SG'})]
  for query,codes in sets:
    if code in codes:return query
  return 'gaming streamer reaction shorts'


def fetch_youtube_search(code,key,after,maxresults=20):
  search_params={'part':'snippet','type':'video','order':'viewCount','q':youtube_search_query(code),
   'publishedAfter':after,'regionCode':code,'maxResults':str(max(1,min(50,maxresults))),'videoDuration':'short'}
  js=get_json(api_url('search',search_params,key))
  ids=[r.get('id',{}).get('videoId') for r in js.get('items',[]) if isinstance(r.get('id'),dict)]
  ids=[x for x in ids if isinstance(x,str)]
  if not ids:return []
  detail=get_json(api_url('videos',{'part':'snippet,statistics,contentDetails','id':','.join(ids)},key))
  by_id={v.get('id'):v for v in detail.get('items',[])}
  out=[]
  for i,vid in enumerate(ids,1):
    if vid in by_id:
      obj=parse_youtube_video(by_id[vid],code,i,source='YouTube localized search')
      if obj:out.append(obj)
  return out


def fetch_invidious(code,base_url):
  host=urllib.parse.urlsplit(base_url)
  if host.scheme!='https' or not host.hostname or host.username or host.password:raise ValueError('Invidious instance must be an HTTPS URL')
  url=base_url.rstrip('/')+'/api/v1/trending?'+urllib.parse.urlencode({'type':'gaming','region':code})
  rows=get_json(url)
  out=[]
  for rank,row in enumerate(rows if isinstance(rows,list) else [],1):
    vid=row.get('videoId')
    if not isinstance(vid,str) or not re.fullmatch('[A-Za-z0-9_-]{11}',vid):continue
    title=normalize_title(row.get('title'))
    if not title:continue
    thumbs=row.get('videoThumbnails') or []
    thumbnail=next((a.get('url') for a in thumbs if a.get('url','').startswith('https://')),f'https://i.ytimg.com/vi/{vid}/hqdefault.jpg')
    duration=parse_int(row.get('lengthSeconds'))
    published=row.get('published')
    dt=datetime.fromtimestamp(published,timezone.utc).isoformat() if isinstance(published,int) and published>0 else None
    out.append({'id':'yt-'+vid,'video_id':vid,'url':f'https://www.youtube.com/watch?v={vid}',
      'title':title,'creator':row.get('author') or 'Unknown channel','creator_id':row.get('authorId') or '',
      'published_at':dt,'thumbnail':thumbnail,'description':str(row.get('description') or '')[:300],
      'views_global':parse_int(row.get('viewCount')),'likes_global':None,'comments_global':None,
      'duration_seconds':duration,'short_length_candidate':bool(duration is not None and duration<=180),
      'format':classification(title),'game':game_name(title),'human_presence':'Not verified from metadata',
      'markets':[code],'market_ranks':{code:rank},'sources':['Invidious gaming trending (third-party)'],
      'source_type':'video','platform':'YouTube','is_live':False})
  return out


def estimate_score(video):
  # Heuristic research priority. Regional rank != per-country view count.
  ranks=[r for r in video.get('market_ranks',{}).values() if isinstance(r,int)]
  rank=min(ranks) if ranks else 50
  reach=min(24,math.log1p(len(video.get('markets',[])))*10.5)
  rank_score=30/math.sqrt(rank)
  age_hours=(sec_age(video.get('published_at')) or 72*3600)/3600
  recency=15*max(0,1-min(age_hours,168)/168)
  views=video.get('views_global') or 0
  global_views_score=min(13,math.log10(views+1)*1.9)
  velocity=video.get('velocity_global_per_day')
  velocity_score=min(18,math.log10(max(0,velocity)+1)*3) if velocity is not None else 0
  return round(min(100,max(0,rank_score+reach+recency+global_views_score+velocity_score)),1)


def error_info(source,code,exc):
  if isinstance(exc,urllib.error.HTTPError):msg=f'HTTP {exc.code}'
  else:msg=str(exc)[:150]
  return {'source':source,'country':code,'error':msg}


def collect(config=None,fetch_trends=fetch_google_trends,fetch_chart=fetch_youtube_chart,fetch_search=fetch_youtube_search,fetch_regions=fetch_youtube_regions,fetch_invid=fetch_invidious,api_key=None):
  conf=dict(DEFAULT_CONFIG)
  if config:conf.update(config)
  catalog=country_catalog()
  countries={x['code']:x for x in catalog}
  prev=read_json(STATE_FILE,{})
  prev_run=int(prev.get('run_number',0))
  run_num=prev_run+1
  key=youtube_key() if api_key is None else api_key
  has_api=bool(key) and bool(conf['youtube_enabled'])
  started=now_iso()
  errors=[];videos={};signals=[]
  coverage={x['code']:{'code':x['code'],'name':x['name'],'region':x['region'],'status':'Not scanned','videos':0,'signals':0,'last_scan':None,'sources':[]} for x in catalog}
  for x in prev.get('countries',[]):
    cc=x.get('code')
    if cc in coverage:
      coverage[cc]['status']='Not scanned this run (last known)' if x.get('last_scan') else 'Not scanned'
      coverage[cc]['last_scan']=x.get('last_scan')
      coverage[cc]['videos']=x.get('videos',0)
      coverage[cc]['signals']=x.get('signals',0)
      coverage[cc]['sources']=x.get('sources',[])
  desired_codes=[c['code'] for c in catalog]
  preferred=[c for c in conf['preferred_countries'] if c in countries]
  total_requests={'google_trends':0,'youtube_chart':0,'youtube_search':0,'invidious':0,'youtube_metadata':0}
  country_video_sets={c:set() for c in desired_codes}
  country_signal_sets={c:set() for c in desired_codes}
  scan_success=set()
  attempted=set()
  public_candidates=desired_codes
  public_codes=round_robin(public_candidates,int(conf['max_public_countries_per_run']),prev_run,preferred)
  if conf['public_trends']:
    trend_rate_limit_errors=0
    for i,code in enumerate(public_codes):
      if conf.get('request_delay_seconds',0)>0 and i:time.sleep(max(0,min(2,float(conf['request_delay_seconds']))))
      total_requests['google_trends']+=1
      attempted.add(code)
      try:
        rows=fetch_trends(code)
        for row in rows:
          signals.append(row)
          country_signal_sets[code].add(row['id'])
        scan_success.add(code)
        coverage[code]['status']='OK — Google Trends'
        coverage[code]['last_scan']=started
        coverage[code]['sources']=['Google Trends RSS']
        trend_rate_limit_errors=0
      except Exception as exc:
        errors.append(error_info('Google Trends',code,exc))
        coverage[code]['status']='Unsupported' if isinstance(exc,urllib.error.HTTPError) and exc.code==400 else 'Source error'
        coverage[code]['last_scan']=started
        if isinstance(exc,urllib.error.HTTPError) and exc.code==429:
          trend_rate_limit_errors+=1
          if trend_rate_limit_errors>=3:
            errors.append({'source':'Google Trends','country':'GLOBAL','error':'Stopped RSS scan after 3 consecutive HTTP 429 responses; remaining markets left unscanned to respect rate limits.'})
            break
  supported_codes=set()
  if has_api:
    try:
      supported_codes={c for c in fetch_regions(key) if c in countries}
      total_requests['youtube_metadata']+=1
    except Exception as exc:
      errors.append(error_info('YouTube region list','GLOBAL',exc))
  if supported_codes:
    # every supported chart can be fetched every run, unless a max is explicitly provided
    chart_codes=round_robin(sorted(supported_codes),int(conf['max_youtube_countries_per_run']),prev_run,preferred)
    if conf.get('youtube_chart'):
      for i,code in enumerate(chart_codes):
        if conf.get('request_delay_seconds',0)>0 and i:time.sleep(max(0,min(2,float(conf['request_delay_seconds']))))
        total_requests['youtube_chart']+=1
        attempted.add(code)
        try:
          rows=fetch_chart(code,key,conf['youtube_results_per_country'])
          for row in rows:
            merge_video(videos,row)
            country_video_sets[code].add(row['id'])
          coverage[code]['last_scan']=started
          coverage[code]['status']='OK — YouTube regional chart'
          coverage[code]['sources']=sorted(set(coverage[code]['sources']+['YouTube regional chart']))
          scan_success.add(code)
        except Exception as exc:
          errors.append(error_info('YouTube chart',code,exc))
          if code not in scan_success:coverage[code]['status']='Source error'
    if conf.get('youtube_search'):
      short_codes=round_robin(sorted(supported_codes),int(conf['max_youtube_search_countries_per_run']),prev_run,preferred)
      after=(datetime.now(timezone.utc)-timedelta(days=7)).isoformat(timespec='seconds').replace('+00:00','Z')
      for i,code in enumerate(short_codes):
        if conf.get('request_delay_seconds',0)>0 and i:time.sleep(max(0,min(2,float(conf['request_delay_seconds']))))
        total_requests['youtube_search']+=1  # country queries attempted; second details request depends on results
        attempted.add(code)
        try:
          rows=fetch_search(code,key,after,20)
          for row in rows:
            merge_video(videos,row)
            country_video_sets[code].add(row['id'])
          coverage[code]['last_scan']=started
          coverage[code]['status']='OK — YouTube market'
          coverage[code]['sources']=sorted(set(coverage[code]['sources']+['YouTube localized search']))
          scan_success.add(code)
        except Exception as exc:errors.append(error_info('YouTube search',code,exc))
  elif not has_api and conf['youtube_enabled']:
    # This is an expected configuration, not a false assertion that a scan happened.
    pass
  if conf.get('invidious_enabled') and conf.get('invidious_instance'):
    iv_codes=round_robin(desired_codes,int(conf['max_invidious_countries_per_run']),prev_run,preferred)
    for i,code in enumerate(iv_codes):
      if conf.get('request_delay_seconds',0)>0 and i:time.sleep(max(0,min(2,float(conf['request_delay_seconds']))))
      total_requests['invidious']+=1
      attempted.add(code)
      try:
        rows=fetch_invid(code,conf['invidious_instance'])
        for row in rows:
          merge_video(videos,row)
          country_video_sets[code].add(row['id'])
        coverage[code]['status']='OK — third-party gaming chart'
        coverage[code]['last_scan']=started
        coverage[code]['sources']=sorted(set(coverage[code]['sources']+['Invidious third-party']))
        scan_success.add(code)
      except Exception as exc:
        errors.append(error_info('Invidious instance',code,exc))
  # Retain recent history for genuine longitudinal comparisons; old observations are marked stale.
  history=read_json(DATA_DIR/'history.json',{})
  previous_observations=history.get('videos',{})
  current_snapshot={}
  for keyv,v in videos.items():
    seen=previous_observations.get(keyv)
    views=v.get('views_global')
    previous_views=seen.get('views') if isinstance(seen,dict) else None
    elapsed=sec_age(seen.get('time')) if isinstance(seen,dict) else None
    if views is not None and isinstance(previous_views,int) and elapsed is not None and elapsed>=3*3600 and views>=previous_views:
      v['velocity_global_per_day']=round((views-previous_views)*86400/elapsed)
    else:v['velocity_global_per_day']=None
    if views is not None:current_snapshot[keyv]={'views':views,'time':started}
    v['market_count']=len(v.get('markets',[]))
    v['trend_score']=estimate_score(v)
    v['first_seen']=seen.get('first_seen',started) if isinstance(seen,dict) else started
    if keyv in current_snapshot:current_snapshot[keyv]['first_seen']=v['first_seen']
    v['last_seen']=started
  # Merge old videos only for short-term historical discovery, never imply a market is currently trending.
  for old in prev.get('videos',[]):
    if old.get('id') in videos:continue
    age=sec_age(old.get('last_seen'))
    if age is not None and age<7*86400:
      old['stale']=True
      videos[old['id']]=old
  new_signals={s['id']:s for s in signals}
  for old in prev.get('signals',[]):
    if old.get('id') not in new_signals and (sec_age(old.get('published_at')) or 1e9)<3*86400:
      old['stale']=True
      new_signals[old['id']]=old
  for code in attempted:
    coverage[code]['videos']=len(country_video_sets[code])
    coverage[code]['signals']=len(country_signal_sets[code])
  sorted_videos=sorted(videos.values(),key=lambda x:(x.get('stale',False),-x.get('trend_score',0),-(x.get('views_global') or 0)))[:4500]
  sorted_signals=sorted(new_signals.values(),key=lambda x:x.get('published_at') or '',reverse=True)[:3000]
  sorted_signals.sort(key=lambda x:x.get('stale',False))
  state={
   'schema':2,'name':'SCOUT Global Country Radar','updated_at':started,'run_number':run_num,
   'mode':'Regional videos + public search signals' if has_api else ('Third-party gaming video results + search signals (unofficial)' if conf.get('invidious_enabled') and conf.get('invidious_instance') else 'Public country search signals only (YouTube API key absent)'),
   'has_personal_youtube_key':has_api,'video_views_are_global':True,
   'regions_supported_by_youtube':len(supported_codes),
   'countries_catalog_total':len(countries),
   'countries_successful_this_run':len(scan_success),
   'countries':list(coverage.values()),'videos':sorted_videos,'signals':sorted_signals,
   'request_counts':total_requests,'errors':errors[:300],
   'quality_notes':['Country rank is a market-level chart/search observation, not country-specific view count.',
    'YouTube view/like/comment statistics are global totals.',
    'Google Trends approximate search traffic is not video views.',
    'Human/facecam presence and Shorts format are not visually verified.',
    'No data or unsupported region does not mean there are no gaming trends.'],
   'sources_active':['Google Trends public RSS']*(bool(conf['public_trends'])) + (['YouTube Data API (personal key)'] if has_api else []) + (['Invidious (third-party best effort)'] if conf.get('invidious_enabled') else []),
  }
  save_json(STATE_FILE,state)
  serial=json.dumps(state,ensure_ascii=False,separators=(',',':')).replace('</','<\\/')
  atomic_text(BOOTSTRAP,'window.SCOUT_BOOTSTRAP='+serial+';\n')
  save_json(DATA_DIR/'history.json',{'videos':{**{k:v for k,v in previous_observations.items() if sec_age(v.get('time')) is not None and sec_age(v.get('time'))<30*86400},**current_snapshot}})
  status={'run_number':run_num,'regions_scanned':len(scan_success),'videos':len(sorted_videos),'signals':len(sorted_signals),'errors':len(errors),'mode':state['mode']}
  print(json.dumps(status,ensure_ascii=False),flush=True)
  return state


def main():
  parser=argparse.ArgumentParser(description='SCOUT local country-by-country trend radar')
  parser.add_argument('--public-only',action='store_true',help='Ignore YouTube API key (country search signals only)')
  parser.add_argument('--dry-run',action='store_true',help='Display planned countries and source status without network')
  args=parser.parse_args()
  conf=read_json(CONFIG_FILE,{})
  if args.public_only:conf['youtube_enabled']=False
  if args.dry_run:
    d={**DEFAULT_CONFIG,**conf}
    print(json.dumps({'country_catalog':len(country_catalog()),'trends_rss_this_run':len(round_robin([x['code'] for x in country_catalog()],int(d['max_public_countries_per_run']),read_json(STATE_FILE,{}).get('run_number',0),d['preferred_countries'])),'youtube_api_key_present':bool(youtube_key()),'youtube_enabled':d['youtube_enabled'],'would_contact_company_accounts':False},indent=2));return
  DATA_DIR.mkdir(parents=True,exist_ok=True)
  with open(DATA_DIR/'scan.lock','a+') as lock:
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
      print('SCOUT: another scan is already running; skipping duplicate run.',flush=True)
      return
    collect(conf)


if __name__=='__main__':
 try:main()
 except Exception as exc:
  print('SCOUT ERROR:',str(exc),file=sys.stderr)
  sys.exit(1)
