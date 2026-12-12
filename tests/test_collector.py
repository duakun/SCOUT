import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import collector as s

RSS=b'''<?xml version="1.0"?><rss xmlns:ht="https://trends.google.com/trending/rss"><channel>
<item><title>Roblox update</title><pubDate>Fri, 11 Dec 2026 10:00:00 GMT</pubDate><ht:approx_traffic>10K+</ht:approx_traffic></item>
<item><title>Celebrity birthday</title><pubDate>Fri, 11 Dec 2026 10:00:00 GMT</pubDate></item>
</channel></rss>'''

def make_video(vid='ABCDE123456', views='1234567'):
 return {'id':vid,'snippet':{'title':'Funny Roblox streamer reaction', 'channelTitle':'Video Creator','channelId':'UC999', 'publishedAt':datetime.now(timezone.utc).isoformat(),'thumbnails':{}},'contentDetails':{'duration':'PT2M31S'},'statistics':{'viewCount':views,'likeCount':'25000'}}

class Tests(unittest.TestCase):
 def test_google_geo_rss_parses_only_gaming(self):
  rec=s.parse_google_trends_rss(RSS,'VN')
  self.assertEqual(len(rec),1)
  self.assertEqual(rec[0]['country'],'VN')
  self.assertEqual(rec[0]['approx_traffic'],'10K+')
  self.assertIn('gaming+shorts',rec[0]['youtube_search'])
 def test_youtube_market_is_not_per_country_views(self):
  v=s.parse_youtube_video(make_video(),'JP',4)
  self.assertEqual(v['views_global'],1234567)
  self.assertEqual(v['market_ranks'],{'JP':4})
  self.assertEqual(v['duration_seconds'],151)
  self.assertTrue(v['short_length_candidate'])
  s.merge_video({'yt-ABCDE123456':v},s.parse_youtube_video(make_video(),'BR',7))
  self.assertEqual(sorted(v['markets']),['BR','JP'])
  self.assertEqual(v['views_global'],1234567)
 def test_country_rotation(self):
  codes=['US','VN','JP','BR','IN','DE','FR']
  a=s.round_robin(codes,3,0,['US'])
  b=s.round_robin(codes,3,1,['US'])
  self.assertEqual(len(a),3)
  self.assertEqual(len(b),3)
  self.assertIn('US',a)
  self.assertNotEqual(a,b)
 def test_collect_public_without_key(self):
  with tempfile.TemporaryDirectory() as tmp:
   out=Path(tmp)
   with patch.object(s,'STATE_FILE',out/'state.json'), patch.object(s,'BOOTSTRAP',out/'bootstrap.js'), patch.object(s,'DATA_DIR',out):
    ans=s.collect(config={'youtube_enabled':False,'max_public_countries_per_run':2,'request_delay_seconds':0,'preferred_countries':['VN']},
       fetch_trends=lambda c:s.parse_google_trends_rss(RSS,c),api_key='',source_registry={})
    self.assertEqual(ans['countries_successful_this_run'],2)
    self.assertEqual(len(ans['signals']),2)
    self.assertEqual(len(ans['videos']),0)
    self.assertFalse(ans['has_personal_youtube_key'])
    self.assertTrue((out/'bootstrap.js').exists())
 def test_collect_youtube_market_rank(self):
  with tempfile.TemporaryDirectory() as tmp:
   out=Path(tmp)
   with patch.object(s,'STATE_FILE',out/'state.json'),patch.object(s,'BOOTSTRAP',out/'bootstrap.js'),patch.object(s,'DATA_DIR',out):
    obj=s.collect(config={'public_trends':False,'youtube_enabled':True,'youtube_search':False,'max_youtube_countries_per_run':0,'request_delay_seconds':0},
      fetch_regions=lambda key:{'US','VN'},fetch_chart=lambda c,key,maxresults:[s.parse_youtube_video(make_video(),c,4 if c=='US' else 1)],api_key='PERSONAL_KEY_TEST',source_registry={})
    self.assertEqual(len(obj['videos']),1)
    self.assertEqual(obj['videos'][0]['market_count'],2)
    self.assertEqual(obj['videos'][0]['market_ranks']['VN'],1)
    self.assertEqual(obj['countries_successful_this_run'],2)
    self.assertTrue(obj['video_views_are_global'])


import contextlib
import types
import urllib.error
from datetime import timedelta

def iso_days_ago(days):return (datetime.now(timezone.utc)-timedelta(days=days)).isoformat(timespec='seconds')

def src_video(vid,views,platform='bilibili',days=1,title='合成大西瓜 小游戏',category='手机游戏',tags=()):
 return {'id':vid,'platform':platform,'region_group':'cn','title':title,'creator':'up','url':'https://example.com/'+vid,
  'thumbnail':'','views':views,'views_global':views,'likes_global':1,'comments_global':1,'duration_seconds':60,'is_short':True,
  'published_at':iso_days_ago(days),'category':category,'tags':list(tags),'source_type':'video','is_live':False,
  'sources':[platform],'markets':['CN'],'market_ranks':{},'description':''}

def live(lid,viewers,platform='huya',title='休闲手游 直播',game='手游'):
 return {'id':lid,'platform':platform,'region_group':'cn','title':title,'streamer':'s','game':game,'viewers':viewers,
  'thumbnail':'','url':'https://example.com/'+lid,'captured_at':iso_days_ago(0)}

def source(platform,kind,fetch):return types.SimpleNamespace(PLATFORM=platform,KIND=kind,fetch=fetch)

def boom(conf):raise RuntimeError('upstream exploded')

BASE={'public_trends':False,'youtube_enabled':False,'request_delay_seconds':0}

@contextlib.contextmanager
def temp_data(prev_state=None):
 with tempfile.TemporaryDirectory() as tmp:
  out=Path(tmp)
  if prev_state is not None:(out/'state.json').write_text(json.dumps(prev_state),encoding='utf-8')
  with patch.object(s,'STATE_FILE',out/'state.json'),patch.object(s,'BOOTSTRAP',out/'bootstrap.js'),patch.object(s,'DATA_DIR',out):
   yield out

class GenreTests(unittest.TestCase):
 def test_english_genres(self):
  self.assertEqual(s.classify_genres('Hyper casual runner 3D gameplay')[0],['hyper_casual'])
  g,m=s.classify_genres('Block Blast puzzle - best mobile game 2026')
  self.assertIn('casual',g);self.assertTrue(m)
  self.assertIn('hybrid_casual',s.classify_genres('Survivor.io roguelike build')[0])
  self.assertIn('hyper_casual',s.classify_genres('Water SORT puzzle level 300')[0])
  self.assertIn('casual',s.classify_genres('Top 10 puzzles of the year')[0])
 def test_chinese_korean_japanese(self):
  g,m=s.classify_genres('合成大西瓜 解压小游戏')
  self.assertEqual(g,['hyper_casual']);self.assertFalse(m)
  self.assertTrue(s.classify_genres('某游戏实况','手机游戏')[1])
  g,m=s.classify_genres('모바일 퍼즐 게임 추천')
  self.assertIn('casual',g);self.assertTrue(m)
  self.assertIn('hybrid_casual',s.classify_genres('방치형 RPG 신작')[0])
  g,m=s.classify_genres('スマホ パズルゲーム')
  self.assertIn('casual',g);self.assertTrue(m)
 def test_word_boundaries(self):
  self.assertEqual(s.classify_genres('Pinterest home decor ideas'),([],False))
  self.assertEqual(s.classify_genres('Studio tour and audio setup'),([],False))
  self.assertEqual(s.classify_genres('Sorting hat ceremony, mergers and stacked deals'),([],False))
  self.assertEqual(s.classify_genres('BIOS update guide'),([],False))
  self.assertIn('hyper_casual',s.classify_genres('Pin puzzle: pull the pin')[0])
  self.assertIn('hyper_casual',s.classify_genres('agar.io funny moments')[0])
  self.assertTrue(s.classify_genres('Gameplay on iOS')[1])
 def test_genres_json_is_loaded_and_editable(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'g.json'
   p.write_text(json.dumps({'casual':['zzword'],'exclude':['spoiler']}),encoding='utf-8')
   try:
    s.genre_rules(p)
    self.assertEqual(s.classify_genres('ZZWORD time')[0],['casual'])
    self.assertEqual(s.classify_genres('zzword spoiler'),([],False))
    self.assertIn('hyper_casual',s.classify_genres('merge game')[0])  # missing keys fall back to defaults
   finally:s._GENRE_RULES=None
  self.assertTrue((Path(s.__file__).parent/'genres.json').exists())
  self.assertIn('hyper_casual',s.classify_genres('hypercasual')[0])
 def test_youtube_video_fields(self):
  row=make_video();row['snippet']['title']='Satisfying mobile game ASMR';row['snippet']['categoryId']='20'
  v=s.parse_youtube_video(row,'US',1)
  self.assertEqual((v['platform'],v['region_group'],v['views'],v['is_short'],v['category']),('youtube','global',1234567,True,'Gaming'))
  self.assertEqual(v['genres'],['hyper_casual']);self.assertTrue(v['is_mobile'])

class QueryRotationTests(unittest.TestCase):
 def test_rotation_by_run(self):
  plans=[s.youtube_search_plan('VN',r) for r in range(6)]
  self.assertGreater(len({q for q,_ in plans}),3)
  self.assertNotEqual(s.youtube_search_query('US',1),s.youtube_search_query('US',2))
  self.assertEqual(s.youtube_search_plan('KR',7),s.youtube_search_plan('KR',7))
  self.assertEqual({d for _,d in plans},{'short','any'})
  self.assertNotEqual(s.youtube_search_plan('US',1)[1],s.youtube_search_plan('US',2)[1])
  queries={q for r in range(20) for q,_ in [s.youtube_search_plan('KR',r)]}
  self.assertTrue(any('모바일' in q for q in queries))
 def test_collect_passes_plan_to_search(self):
  calls=[]
  def search(code,key,after,n,query=None,duration=None):
   calls.append((code,query,duration));return []
  with temp_data():
   st=s.collect(config={**BASE,'youtube_enabled':True,'youtube_chart':False,'max_youtube_search_countries_per_run':3},
     fetch_regions=lambda key:{'US','VN','KR','JP'},fetch_search=search,api_key='K',source_registry={})
  self.assertEqual(len(calls),3)
  for code,q,d in calls:self.assertEqual((q,d),s.youtube_search_plan(code,st['run_number']))
  self.assertEqual(len(st['youtube_search_plan']),3)

class SourceCollectTests(unittest.TestCase):
 def test_source_failure_isolated(self):
  reg={'bilibili':source('bilibili','video',lambda c:[src_video('bili-1',500),src_video('bili-2',900)]),
   'acfun':source('acfun','video',boom),
   'huya':source('huya','live',lambda c:[live('huya-1',10)]),
   'soop':source('soop','live',lambda c:{'not':'a list'})}
  with temp_data() as out:
   st=s.collect(config=BASE,api_key='',source_registry=reg)
   self.assertTrue((out/'bootstrap.js').read_text(encoding='utf-8').startswith('window.SCOUT_BOOTSTRAP={'))
  ss=st['sources_status']
  self.assertEqual((ss['bilibili']['ok'],ss['bilibili']['count'],ss['bilibili']['platform'],ss['bilibili']['kind']),(True,2,'bilibili','video'))
  self.assertFalse(ss['acfun']['ok']);self.assertIn('upstream exploded',ss['acfun']['error'])
  self.assertEqual((ss['huya']['ok'],ss['huya']['count'],ss['huya']['kind']),(True,1,'live'))
  for k in ('youtube','google_trends'):self.assertIn(k,ss)
  for entry in ss.values():self.assertTrue({'ok','count','error','checked_at','platform','kind'}<=set(entry))
  self.assertEqual([v['id'] for v in st['videos']],['bili-2','bili-1'])
  v=st['videos'][0]
  self.assertTrue(v['is_mobile']);self.assertEqual(v['genres'],['hyper_casual'])
  self.assertEqual(st['ranking_rule'],'views_desc')
  self.assertTrue(any(e['source']=='acfun' for e in st['errors']))
 def test_disabled_source_not_called(self):
  called=[]
  reg={'bilibili':source('bilibili','video',lambda c:called.append(1) or [])}
  with temp_data():
   st=s.collect(config={**BASE,'sources':{'bilibili':False}},api_key='',source_registry=reg)
  self.assertEqual(called,[])
  self.assertIsNone(st['sources_status']['bilibili']['ok'])
 def test_missing_sources_package(self):
  with temp_data(), patch.object(s,'load_source_registry',lambda:({},'import failed: ModuleNotFoundError: No module named sources')):
   st=s.collect(config=BASE,api_key='')
  self.assertFalse(st['sources_status']['sources_package']['ok'])
  self.assertIn('import failed',st['sources_status']['sources_package']['error'])
 def test_lives_sorted_capped_and_replaced(self):
  reg={'huya':source('huya','live',lambda c:[live('huya-%d'%i,i*10) for i in range(8)]),
   'douyu':source('douyu','live',lambda c:[live('douyu-1',35,'douyu','王者荣耀','王者荣耀'),live('douyu-2','1000','douyu')])}
  prev={'run_number':3,'lives':[live('old-1',10**9)]}
  with temp_data(prev):
   st=s.collect(config={**BASE,'max_lives':5},api_key='',source_registry=reg)
  # sorted by viewers; each platform reserves min(30, 5//2)=2 slots, so douyu-1 (35) beats huya-4 (40)
  self.assertEqual([x['viewers'] for x in st['lives']],[1000,70,60,50,35])
  with temp_data(prev):
   st2=s.collect(config={**BASE,'max_lives':5,'min_lives_per_platform':0},api_key='',source_registry=reg)
  self.assertEqual([x['viewers'] for x in st2['lives']],[1000,70,60,50,40])
  self.assertNotIn('old-1',[x['id'] for x in st['lives']])
  self.assertTrue(all('genres' in x and 'is_mobile' in x for x in st['lives']))
  self.assertTrue(st['lives'][0]['is_mobile'])
 def test_migrates_old_youtube_video(self):
  old={'id':'yt-OLDVIDEO123','video_id':'OLDVIDEO123','title':'Merge puzzle mobile game','views_global':4200,'duration_seconds':45,
   'published_at':iso_days_ago(3),'last_seen':iso_days_ago(2),'markets':['US'],'market_ranks':{'US':3},'sources':['YouTube regional chart'],'platform':'YouTube'}
  old2=dict(old,id='yt-OLDVIDEO456',title='Long gameplay',duration_seconds=900);old2.pop('platform')
  ancient=dict(old,id='yt-ANCIENT0001',published_at=iso_days_ago(90),last_seen=iso_days_ago(20))
  with temp_data({'run_number':5,'videos':[old,old2,ancient]}):
   st=s.collect(config=BASE,api_key='',source_registry={})
  by={v['id']:v for v in st['videos']}
  self.assertNotIn('yt-ANCIENT0001',by)
  v=by['yt-OLDVIDEO123']
  self.assertEqual((v['platform'],v['region_group'],v['views'],v['is_short'],v['stale']),('youtube','global',4200,True,True))
  self.assertIn('hyper_casual',v['genres']);self.assertIn('casual',v['genres']);self.assertTrue(v['is_mobile'])
  self.assertEqual((by['yt-OLDVIDEO456']['platform'],by['yt-OLDVIDEO456']['is_short']),('youtube',False))
  self.assertEqual(st['run_number'],6)
 def test_daily_aggregation(self):
  vids=[src_video('b1',100,days=0),src_video('b2',50,days=0),src_video('a1',7,'acfun',days=0),src_video('b3',30,days=2),src_video('b4',999,days=45)]
  reg={'bilibili':source('bilibili','video',lambda c:[v for v in vids if v['platform']=='bilibili']),
   'acfun':source('acfun','video',lambda c:[v for v in vids if v['platform']=='acfun'])}
  with temp_data():
   st=s.collect(config=BASE,api_key='',source_registry=reg)
  today=datetime.now(timezone.utc).date()
  d=st['daily']
  self.assertEqual(len(d),30)
  self.assertEqual(d[today.isoformat()],{'bilibili':150,'acfun':7})
  self.assertEqual(d[(today-timedelta(days=2)).isoformat()],{'bilibili':30})
  self.assertNotIn((today-timedelta(days=45)).isoformat(),d)
  self.assertEqual(sum(sum(x.values()) for x in d.values()),187)
 def test_max_videos_cap_prefers_recent_then_views(self):
  vids=[src_video('b%02d'%i,1000+i,days=1) for i in range(10)]+[src_video('old',10**9,days=60)]
  reg={'bilibili':source('bilibili','video',lambda c:vids)}
  with temp_data():
   st=s.collect(config={**BASE,'max_videos':5},api_key='',source_registry=reg)
  self.assertEqual([v['id'] for v in st['videos']],['b09','b08','b07','b06','b05'])
 def test_videos_older_than_30_days_dropped_even_under_cap(self):
  vids=[src_video('c-new',10,'chzzk',days=2),src_video('c-2024',10**8,'chzzk',days=400),src_video('c-31',10**7,'chzzk',days=31)]
  with temp_data():
   st=s.collect(config=BASE,api_key='',source_registry={'chzzk':source('chzzk','video',lambda c:vids)})
  self.assertEqual([v['id'] for v in st['videos']],['c-new'])
  self.assertEqual(st['sources_status']['chzzk']['count'],3)
 def test_max_videos_cap_reserves_each_platform(self):
  vids=[src_video('b%02d'%i,10**6+i) for i in range(10)]+[src_video('a%d'%i,5+i,'acfun') for i in range(3)]
  reg={'bilibili':source('bilibili','video',lambda c:[v for v in vids if v['platform']=='bilibili']),
   'acfun':source('acfun','video',lambda c:[v for v in vids if v['platform']=='acfun'])}
  with temp_data():
   st=s.collect(config={**BASE,'max_videos':6,'min_videos_per_platform':2},api_key='',source_registry=reg)
  ids=[v['id'] for v in st['videos']]
  self.assertEqual(len(ids),6)
  self.assertEqual(sum(1 for i in ids if i.startswith('a')),2)
  self.assertEqual(st['platform_counts'],{'bilibili':4,'acfun':2})
 def test_no_api_key_in_errors(self):
  key='AIzaSECRETKEY_123456789'
  def regions(k):raise urllib.error.URLError('bad url https://www.googleapis.com/youtube/v3/i18nRegions?part=snippet&key='+k)
  def leaky(conf):raise ValueError('failed GET https://api.example.com/x?api_key=abc123&key='+key)
  with temp_data() as out:
   st=s.collect(config={**BASE,'youtube_enabled':True},fetch_regions=regions,api_key=key,source_registry={'soop':source('soop','live',leaky)})
   files=(out/'state.json').read_text(encoding='utf-8')+(out/'bootstrap.js').read_text(encoding='utf-8')
  self.assertNotIn(key,files);self.assertNotIn('abc123',files)
  self.assertTrue(st['errors'])
  self.assertFalse(st['sources_status']['youtube']['ok'])
  for e in st['errors']:self.assertNotIn(key,e['error'])
  err=urllib.error.HTTPError('https://x?key='+key,403,'Forbidden',{},None)
  try:self.assertEqual(s.error_info('YouTube search','US',err,key)['error'],'HTTP 403')
  finally:err.close()

class HotGamesTests(unittest.TestCase):
 GAME={'id':'1','name':'Tidy Room!','icon':'https://is1-ssl.mzstatic.com/a/256x256bb.png','ranks':{'us':1}}
 def test_off_by_default_and_no_network(self):
  def never(*a,**k):raise AssertionError('must not fetch when hot_games is off')
  with temp_data():
   st=s.collect(config=BASE,api_key='',source_registry={},fetch_hot_games=never)
  self.assertIsNone(st['hot_games'])
  self.assertEqual((st['sources_status']['appstore']['enabled'],st['sources_status']['appstore']['ok']),(False,None))
 def test_success_passes_classifier(self):
  seen={}
  def fetch(conf,classify):
   seen['cls']=classify;return {'games':[self.GAME,{'id':'2'}],'countries':['us'],'errors':[]}
  with temp_data():
   st=s.collect(config={**BASE,'hot_games':True},api_key='',source_registry={},fetch_hot_games=fetch)
  self.assertIs(seen['cls'],s.classify_genres)
  self.assertEqual([g['id'] for g in st['hot_games']['games']],['1'])  # rows without an icon are dropped
  self.assertFalse(st['hot_games']['stale'])
  self.assertEqual((st['sources_status']['appstore']['ok'],st['sources_status']['appstore']['count'],st['sources_status']['appstore']['kind']),(True,1,'chart'))
 def test_failure_keeps_previous_list_marked_stale(self):
  def boom(conf,classify):raise OSError('apple down')
  prev={'run_number':1,'hot_games':{'games':[self.GAME],'countries':['us'],'captured_at':'2026-12-12T02:00:00+00:00','stale':False}}
  with temp_data(prev):
   st=s.collect(config={**BASE,'hot_games':True},api_key='',source_registry={},fetch_hot_games=boom)
  self.assertTrue(st['hot_games']['stale'])
  self.assertEqual(st['hot_games']['games'][0]['id'],'1')
  self.assertFalse(st['sources_status']['appstore']['ok'])
  self.assertIn('apple down',st['sources_status']['appstore']['error'])


if __name__=='__main__':unittest.main()
