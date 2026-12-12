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
  'hot_games':False,
  'max_invidious_countries_per_run':30,
  'youtube_search_results_per_country':20,
  'max_videos':1500,
  'max_lives':200,
  'min_videos_per_platform':150,
  'min_lives_per_platform':30,
  'source_timeout_seconds':300,
  'sources':{'bilibili':True,'acfun':True,'chzzk':True,'chzzk_live':True,'soop':True,'huya':True,'douyu':True}
}
GAMES=['roblox','minecraft','fortnite','free fire','pubg','bgmi','mobile legends','mlbb','brawl stars','clash royale','clash of clans','subway surfers','pokemon','pokémon','genshin','honkai','fnaf','five nights at freddy','among us','valorant','league of legends','lol worlds','esports','e-sports','gta','grand theft auto','call of duty','dota','counter strike','cs2','steam deck','nintendo','playstation','xbox','gameplay','videogame','video game','game streamer','streamer','streaming game','gaming','game jam','mobile game','game thủ','trò chơi','game online','trò chơi điện tử','เกม','เกมมือถือ','เกมมิ่ง','ゲーム','ゲーマー','実況','ゲーム実況','ゲーム配信','手游','游戏','游戏主播','电竞','電競','遊戲','игра','игры','стример','киберспорт','게임','게임방송','e스포츠','모바일게임','jogos','jogo','jogador','juegos','juego','videojuegos','streamers','jeu vidéo','jeux vidéo','videospiele','videogioco','gameplay','bermain game','permainan','lanzamiento videojuego','ألعاب','العاب','ألعاب فيديو','الستريمر','ستريمر','الألعاب الإلكترونية','गेमिंग','गेमप्ले','वीडियो गेम','গেমিং','গেমপ্লে','oyun yayıncısı','oyun videoları','videogiochi','jogos eletrônicos','gry komputerowe','gier','геймер','стримера','משחקי מחשב','גיימינג','بازی ویدیویی','بازی رایانه ای']
GAME_LABELS=[('Roblox',['roblox']),('Minecraft',['minecraft']),('Free Fire',['free fire']),('Fortnite',['fortnite']),('PUBG / BGMI',['pubg','bgmi']),('Mobile Legends',['mobile legends','mlbb']),('Brawl Stars',['brawl stars']),('Clash Royale',['clash royale']),('Valorant',['valorant']),('GTA',['gta','grand theft auto']),('Pokémon',['pokemon','pokémon']),('Call of Duty',['call of duty','cod']),('Genshin Impact',['genshin']),('Among Us',['among us']),('League of Legends',['league of legends','lol worlds'])]
REACTION_TOKENS=['reaction','reacts','reacting','rage','screaming','shocked','omg','facecam','streamer','実況','リアクション','реакция','반응','reação','reaksi','reaccion','реагирует','reagindo','khóc thét','hoảng hốt']
COMEDY_TOKENS=['funny','comedy','meme','troll','prank','hilarious','fails','fail','ضحك','gracioso','humor','hài','komedi','engraçado','웃긴']
CHALLENGE_TOKENS=['challenge','speedrun','world record','noob vs','pro vs','impossible','thử thách','전설','挑战','挑戦','desafio','desafío','задание']
GENRES_FILE=ROOT/'genres.json'
GENRE_KEYS=('hyper_casual','casual','hybrid_casual')
# Used only when genres.json is missing or unreadable; genres.json is the editable source of truth.
DEFAULT_GENRES={
  'hyper_casual':['hyper casual','hypercasual','runner','run 3d','merge','stack','sort','screw','pin puzzle','pull the pin','.io','io game','satisfying','asmr game','idle tap','解压','跑酷','合成','小游戏','하이퍼캐주얼','하이퍼 캐주얼'],
  'casual':['casual game','puzzle','match 3','match-3','block blast','block puzzle','solitaire','word game','hidden object','coloring','消除','益智','休闲','三消','퍼즐','캐주얼','パズル','カジュアル'],
  'hybrid_casual':['hybrid casual','hybridcasual','survivor','survivors','roguelike','roguelite','idle rpg','merge rpg','tower defense','割草','放置','肉鸽','塔防','방치형','로그라이크','디펜스'],
  'mobile_signals':['mobile','android','ios','iphone','app store','google play','playable ad','mobile game','game mobile','手游','手机游戏','手機遊戲','모바일','모바일게임','スマホゲーム','スマホ'],
  'exclude':[]}
RECENT_DAYS=30
YOUTUBE_CATEGORIES={'1':'Film & Animation','10':'Music','17':'Sports','20':'Gaming','22':'People & Blogs','23':'Comedy','24':'Entertainment','26':'Howto & Style','27':'Education','28':'Science & Technology'}
# Casual-focused YouTube search rotation. Each market cycles through its localized queries plus the global ones.
YOUTUBE_GLOBAL_QUERIES=['hyper casual game','satisfying mobile game','puzzle game mobile','mobile game ads','hybrid casual game','idle mobile game','casual mobile game','merge game mobile','sort puzzle game','block puzzle game']
YOUTUBE_LOCAL_QUERIES={
  'VN':['game mobile giải trí','game giải đố mobile','game mobile hay nhất'],
  'KR':['모바일 캐주얼 게임','모바일 퍼즐 게임','방치형 모바일 게임'],
  'JP':['スマホ パズルゲーム','スマホゲーム 広告','カジュアルゲーム スマホ'],
  'CN':['休闲手游','解压小游戏','益智手游'],
  'TW':['休閒手遊','手機遊戲 解壓','益智手遊'],
  'HK':['休閒手遊','手機遊戲 解壓','益智手遊'],
  'TH':['เกมมือถือ แคชชวล','เกมพัซเซิล มือถือ'],
  'ID':['game santai android','game puzzle android','game hyper casual'],
  'BR':['jogo casual celular','jogo de quebra-cabeça celular'],
  'PT':['jogo casual celular'],
  'ES':['juegos casuales móvil','juego de puzzle móvil'],
  'MX':['juegos casuales celular','juego de puzzle celular'],
  'AR':['juegos casuales celular'],'CO':['juegos casuales celular'],
  'RU':['казуальные игры на телефон','головоломки на андроид'],
  'TR':['mobil bulmaca oyunu','hyper casual oyun']}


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


_GENRE_RULES=None
_CJK=re.compile('[぀-ヿ㐀-䶿一-鿿豈-﫿ᄀ-ᇿ㄰-㆏가-힯]')


def keyword_pattern(token):
  """Latin tokens match whole words (optional plural 's'); CJK/Hangul/kana tokens match as substrings."""
  t=str(token).casefold().strip()
  if not t:return None
  if _CJK.search(t):return re.escape(t)
  word='0-9a-z' if t.isascii() else r'^\W_'
  pat=re.escape(t)
  if t[-1].isalnum():pat+=r'(?:s)?(?![%s])'%word
  if t[0].isalnum():pat=r'(?<![%s])'%word+pat
  return pat


def genre_rules(path=None):
  """Compile genres.json once (cached). Pass a path to reload from another file."""
  global _GENRE_RULES
  if _GENRE_RULES is not None and path is None:return _GENRE_RULES
  raw=read_json(path or GENRES_FILE,None)
  if not isinstance(raw,dict):raw={}
  rules={}
  for name,default in DEFAULT_GENRES.items():
    tokens=raw.get(name,default)
    if not isinstance(tokens,list):tokens=default
    pats=[p for p in (keyword_pattern(x) for x in tokens if isinstance(x,str)) if p]
    rules[name]=re.compile('|'.join(pats)) if pats else None
  _GENRE_RULES=rules
  return rules


def classify_genres(title,extra=''):
  """-> (genres, is_mobile). extra is the category and tags joined (e.g. Bilibili '手机游戏')."""
  rules=genre_rules()
  text=(str(title or '')+' \n '+str(extra or '')).casefold()
  if rules.get('exclude') and rules['exclude'].search(text):return [],False
  genres=[g for g in GENRE_KEYS if rules.get(g) and rules[g].search(text)]
  return genres,bool(rules.get('mobile_signals') and rules['mobile_signals'].search(text))


def genre_extra(item):
  tags=item.get('tags') or []
  if not isinstance(tags,list):tags=[str(tags)]
  return ' '.join([str(item.get('category') or '')]+[str(t) for t in tags])


def apply_genres(item,title_key='title',extra=None):
  genres,mobile=classify_genres(item.get(title_key),genre_extra(item) if extra is None else extra)
  item['genres']=genres
  item['is_mobile']=mobile
  return item


def migrate_video(v):
  """Bring a saved or third-party video record up to the multi-platform shape."""
  platform=str(v.get('platform') or 'youtube').strip().lower() or 'youtube'
  v['platform']=platform
  if not v.get('region_group'):v['region_group']='global' if platform=='youtube' else ''
  if v.get('views') is None:v['views']=v.get('views_global')
  if v.get('views_global') is None and v.get('views') is not None:v['views_global']=v['views']
  if v.get('is_short') is None:
    dur=v.get('duration_seconds')
    v['is_short']=bool(dur<=180) if isinstance(dur,(int,float)) else bool(v.get('short_length_candidate'))
  v.setdefault('short_length_candidate',v['is_short'])
  for k,default in (('sources',[]),('markets',[]),('market_ranks',{}),('tags',[])):
    if not isinstance(v.get(k),type(default)):v[k]=type(default)()
  v.setdefault('source_type','video')
  v.setdefault('is_live',False)
  title=normalize_title(v.get('title'))
  v.setdefault('format',classification(title))
  v.setdefault('game',game_name(title))
  return apply_genres(v)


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
  views=parse_int(stats.get('viewCount'))
  tags=[normalize_title(t) for t in (snippet.get('tags') or []) if isinstance(t,str)][:8]
  category=YOUTUBE_CATEGORIES.get(str(snippet.get('categoryId') or ''),'')
  return apply_genres({'id':'yt-'+vid,'video_id':vid,'url':'https://www.youtube.com/watch?v='+vid,
   'title':title,'creator':snippet.get('channelTitle') or 'Unknown channel','creator_id':snippet.get('channelId') or '',
   'published_at':snippet.get('publishedAt'),'thumbnail':thumb,'description':(snippet.get('description') or '')[:200],
   'views':views,'views_global':views,'likes_global':parse_int(stats.get('likeCount')),
   'comments_global':parse_int(stats.get('commentCount')),'duration_seconds':dur,
   'is_short':bool(dur is not None and dur<=180),
   'short_length_candidate': bool(dur is not None and dur<=180),
   'category':category,'tags':tags,
   'format':classification(title),'game':game_name(title),
   'human_presence':'Not verified from metadata',
   'markets':[country],'market_ranks':{country:rank if source=='YouTube regional chart' else None},
   'sources':[source],'source_type':'video','platform':'youtube','region_group':'global','is_live':False})


def merge_video(saved,video):
  key=video['id']
  if key not in saved:
    saved[key]=video;return
  old=saved[key]
  # Keep the most recently obtained public global stats; merge independent countries.
  for k in ['title','thumbnail','creator','creator_id','views','views_global','likes_global','comments_global','duration_seconds','description','published_at','short_length_candidate','is_short','format','game','genres','is_mobile','platform','region_group','category','tags','url']:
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


def youtube_search_plan(code,run_number=0):
  """Deterministic (query, videoDuration) for a market and run: different runs cover different casual queries.
  The query advances by one each run; the duration alternates short/any and flips phase after every full cycle,
  so every query is eventually tried with both durations."""
  pool=YOUTUBE_LOCAL_QUERIES.get(code,[])+YOUTUBE_GLOBAL_QUERIES
  seed=sum(ord(ch)*(i+1) for i,ch in enumerate(str(code)))
  step=int(run_number)+seed
  query=pool[step%len(pool)]
  duration='short' if (step+step//len(pool))%2==0 else 'any'
  return query,duration


def youtube_search_query(code,run_number=0):return youtube_search_plan(code,run_number)[0]


def fetch_youtube_search(code,key,after,maxresults=20,query=None,duration='short'):
  search_params={'part':'snippet','type':'video','order':'viewCount','q':query or youtube_search_query(code),
   'publishedAfter':after,'regionCode':code,'maxResults':str(max(1,min(50,maxresults))),'videoDuration':duration if duration in ('short','medium','long','any') else 'any'}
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
      'source_type':'video','platform':'youtube','is_live':False})
  return [migrate_video(v) for v in out]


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


def scrub_secret(msg,secret=None):
  """Remove API keys from any error text: the literal secret and any key=/api_key= URL parameter."""
  msg=str(msg)
  if secret:msg=msg.replace(secret,'[redacted]')
  return re.sub(r'(?i)((?:api_?)?key=)[^&\s\'"]+',r'\1[redacted]',msg)


def error_message(exc,secret=None):
  if isinstance(exc,urllib.error.HTTPError):return f'HTTP {exc.code}'
  text=str(exc) or type(exc).__name__
  return scrub_secret(text,secret)[:150]


def error_info(source,code,exc,secret=None):
  return {'source':source,'country':code,'error':error_message(exc,secret)}


def load_source_registry():
  """-> (registry, import_error). The collector must keep working (YouTube only) if `sources` is missing or broken."""
  try:
    import sources
    registry=getattr(sources,'ALL',None)
    if not isinstance(registry,dict):return {},'sources.ALL missing or not a dict'
    return registry,None
  except Exception as exc:
    return {},'import failed: '+type(exc).__name__+': '+scrub_secret(str(exc))[:150]


def normalize_source_video(item,platform):
  if not isinstance(item,dict):return None
  vid=item.get('id');title=normalize_title(item.get('title'))
  if not vid or not title:return None
  v=dict(item)
  v['id']=str(vid);v['title']=title
  v.setdefault('platform',platform)
  for k in ('views','views_global','likes_global','comments_global','duration_seconds'):
    if v.get(k) is not None:v[k]=parse_int(v[k])
  if v.get('views') is None:v['views']=v.get('views_global')
  if not v.get('sources'):v['sources']=[str(v.get('platform') or platform)]
  v.setdefault('human_presence','Not verified from metadata')
  migrate_video(v)
  v['format']=classification(title);v['game']=game_name(title)
  return v


def normalize_live(item,platform):
  if not isinstance(item,dict) or not item.get('id'):return None
  v=dict(item)
  v['id']=str(v['id'])
  v['platform']=str(v.get('platform') or platform).lower()
  v['title']=normalize_title(v.get('title'))
  v['viewers']=parse_int(v.get('viewers')) or 0
  v.setdefault('is_live',True)
  v.setdefault('source_type','live')
  return apply_genres(v,extra=str(v.get('game') or ''))


def run_sources(registry,conf,started,import_error=None):
  """Fetch every enabled platform source in parallel; one failure never affects the others.
  -> (videos, lives, status, errors)."""
  enabled=conf.get('sources') if isinstance(conf.get('sources'),dict) else {}
  status={};videos=[];lives=[];errs=[]
  if import_error:
    status['sources_package']={'ok':False,'count':0,'error':import_error,'checked_at':started,'platform':'','kind':'package','enabled':True}
    errs.append({'source':'sources package','country':'GLOBAL','error':import_error})
  jobs={}
  for name,mod in (registry or {}).items():
    platform=str(getattr(mod,'PLATFORM',name) or name).lower()
    kind='live' if getattr(mod,'KIND','video')=='live' else 'video'
    if not enabled.get(name,True):
      status[name]={'ok':None,'count':0,'error':'disabled in config','checked_at':started,'platform':platform,'kind':kind,'enabled':False}
      continue
    jobs[name]=(mod,platform,kind)
  if not jobs:return videos,lives,status,errs
  timeout=max(10,float(conf.get('source_timeout_seconds',300)))
  pool=concurrent.futures.ThreadPoolExecutor(max_workers=min(4,len(jobs)))
  futures={name:pool.submit(job[0].fetch,dict(conf)) for name,job in jobs.items()}
  for name,(mod,platform,kind) in jobs.items():
    entry={'ok':False,'count':0,'error':None,'checked_at':started,'platform':platform,'kind':kind,'enabled':True}
    try:
      rows=futures[name].result(timeout=timeout)
      rows=rows if isinstance(rows,list) else []
      norm=normalize_live if kind=='live' else normalize_source_video
      good=[x for x in (norm(r,platform) for r in rows) if x]
      (lives if kind=='live' else videos).extend(good)
      entry['ok']=True;entry['count']=len(good)
    except concurrent.futures.TimeoutError:
      entry['error']=f'timed out after {int(timeout)}s'
    except Exception as exc:
      entry['error']=error_message(exc)
    entry['checked_at']=now_iso()
    if entry['error']:errs.append({'source':name,'country':'GLOBAL','error':entry['error']})
    status[name]=entry
  pool.shutdown(wait=False)
  return videos,lives,status,errs


def collect_hot_games(conf,prev,started,fetcher=None):
  """Top casual games on the App Store (real icons, hotlinked). Falls back to the previous list, marked stale.
  -> (hot_games dict|None, status)."""
  old=prev.get('hot_games') if isinstance(prev.get('hot_games'),dict) else None
  status={'ok':None,'count':0,'error':None,'checked_at':started,'platform':'appstore','kind':'chart','enabled':bool(conf.get('hot_games'))}
  if not conf.get('hot_games'):
    status['error']='disabled in config'
    return old,status
  try:
    if fetcher is None:
      from sources import appstore
      fetcher=appstore.fetch
    res=fetcher(dict(conf),classify=classify_genres)
    games=[g for g in (res or {}).get('games',[]) if isinstance(g,dict) and g.get('id') and g.get('icon')]
    if not games:raise ValueError('no casual games found in the App Store charts')
    status.update(ok=True,count=len(games),error=('; '.join(res.get('errors') or [])[:200] or None))
    status['checked_at']=now_iso()
    return {'games':games,'countries':res.get('countries') or [],'captured_at':res.get('captured_at') or started,'stale':False},status
  except Exception as exc:
    status.update(ok=False,error=error_message(exc),checked_at=now_iso())
    if old:old=dict(old,stale=True)
    return old,status


def is_recent(v,now=None,days=RECENT_DAYS):
  dt=date_parse(v.get('published_at')) or date_parse(v.get('first_seen'))
  return bool(dt and dt>=(now or datetime.now(timezone.utc))-timedelta(days=days))


def is_relevant(v):
  return bool(v.get('genres') or v.get('is_mobile') or 'YouTube localized search' in (v.get('sources') or []))


def cap_with_reserve(ranked,limit,min_per_platform=0):
  """Keep the first `limit` items of an already-ranked list, but first give every platform up to
  min_per_platform slots (shrunk so the reservations fit) so one platform cannot crowd out the rest."""
  if limit<=0 or len(ranked)<=limit:return list(ranked)
  platforms={v.get('platform') for v in ranked}
  reserve=min(max(0,int(min_per_platform)),limit//max(1,len(platforms)))
  chosen=[];taken=set();per={}
  for i,v in enumerate(ranked):
    p=v.get('platform')
    if per.get(p,0)<reserve:chosen.append(v);taken.add(i);per[p]=per.get(p,0)+1
  for i,v in enumerate(ranked):
    if len(chosen)>=limit:break
    if i not in taken:chosen.append(v)
  return chosen


def select_videos(videos,max_videos,min_per_platform=0,now=None):
  """Drop videos published more than 30 days ago, then cap: recent first, then casual/mobile-relevant, then views desc.
  Each platform first gets up to min_per_platform slots so high-view YouTube charts cannot crowd out
  smaller platforms. Result is sorted by views desc (the dashboard ranking rule)."""
  now=now or datetime.now(timezone.utc)
  cutoff=now-timedelta(days=RECENT_DAYS)
  # Strict 30-day window by published_at (e.g. CHZZK relevance search returns videos from years ago).
  # Videos without a parseable published_at fall back to first_seen inside is_recent.
  videos=[v for v in videos if not ((dt:=date_parse(v.get('published_at'))) and dt<cutoff)]
  ranked=sorted(videos,key=lambda v:(not is_recent(v,now),not is_relevant(v),-(v.get('views') or 0)))
  ranked=cap_with_reserve(ranked,max_videos,min_per_platform)
  return sorted(ranked,key=lambda v:-(v.get('views') or 0))


def daily_views(videos,now=None,days=RECENT_DAYS):
  """{published date (UTC): {platform: total current views of videos published that day}} for the last `days` days."""
  today=(now or datetime.now(timezone.utc)).date()
  daily={(today-timedelta(days=i)).isoformat():{} for i in range(days-1,-1,-1)}
  for v in videos:
    dt=date_parse(v.get('published_at'))
    if not dt:continue
    day=daily.get(dt.date().isoformat())
    if day is None:continue
    p=v.get('platform') or 'youtube'
    day[p]=day.get(p,0)+(v.get('views') or 0)
  return daily


def collect(config=None,fetch_trends=fetch_google_trends,fetch_chart=fetch_youtube_chart,fetch_search=fetch_youtube_search,fetch_regions=fetch_youtube_regions,fetch_invid=fetch_invidious,api_key=None,source_registry=None,fetch_hot_games=None):
  """source_registry: dict name -> module (KIND, PLATFORM, fetch(config)). None loads sources.ALL.
  fetch_hot_games(config, classify) -> {'games':[...],...}; None uses sources.appstore when config hot_games is on."""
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
  now=datetime.now(timezone.utc)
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
  sources_status={}
  public_candidates=desired_codes
  public_codes=round_robin(public_candidates,int(conf['max_public_countries_per_run']),prev_run,preferred)
  trends_ok=0;trends_errors=[]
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
        trends_ok+=1
        coverage[code]['status']='OK — Google Trends'
        coverage[code]['last_scan']=started
        coverage[code]['sources']=['Google Trends RSS']
        trend_rate_limit_errors=0
      except Exception as exc:
        errors.append(error_info('Google Trends',code,exc));trends_errors.append(errors[-1]['error'])
        coverage[code]['status']='Unsupported' if isinstance(exc,urllib.error.HTTPError) and exc.code==400 else 'Source error'
        coverage[code]['last_scan']=started
        if isinstance(exc,urllib.error.HTTPError) and exc.code==429:
          trend_rate_limit_errors+=1
          if trend_rate_limit_errors>=3:
            errors.append({'source':'Google Trends','country':'GLOBAL','error':'Stopped RSS scan after 3 consecutive HTTP 429 responses; remaining markets left unscanned to respect rate limits.'})
            break
  sources_status['google_trends']={'ok':(trends_ok>0) if conf['public_trends'] else None,'count':len(signals),
    'error':(None if not trends_errors else f'{len(trends_errors)} market(s) failed, e.g. {trends_errors[0]}') if conf['public_trends'] else 'disabled in config',
    'checked_at':now_iso(),'platform':'google_trends','kind':'signal','enabled':bool(conf['public_trends'])}
  supported_codes=set()
  yt_ok=0;yt_errors=[];search_plan=[]
  if has_api:
    try:
      supported_codes={c for c in fetch_regions(key) if c in countries}
      total_requests['youtube_metadata']+=1
    except Exception as exc:
      errors.append(error_info('YouTube region list','GLOBAL',exc,key));yt_errors.append(errors[-1]['error'])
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
          yt_ok+=1
          coverage[code]['last_scan']=started
          coverage[code]['status']='OK — YouTube regional chart'
          coverage[code]['sources']=sorted(set(coverage[code]['sources']+['YouTube regional chart']))
          scan_success.add(code)
        except Exception as exc:
          errors.append(error_info('YouTube chart',code,exc,key));yt_errors.append(errors[-1]['error'])
          if code not in scan_success:coverage[code]['status']='Source error'
    if conf.get('youtube_search'):
      short_codes=round_robin(sorted(supported_codes),int(conf['max_youtube_search_countries_per_run']),prev_run,preferred)
      after=(datetime.now(timezone.utc)-timedelta(days=7)).isoformat(timespec='seconds').replace('+00:00','Z')
      per_country=int(conf.get('youtube_search_results_per_country',20))
      for i,code in enumerate(short_codes):
        if conf.get('request_delay_seconds',0)>0 and i:time.sleep(max(0,min(2,float(conf['request_delay_seconds']))))
        total_requests['youtube_search']+=1  # country queries attempted; second details request depends on results
        attempted.add(code)
        query,duration=youtube_search_plan(code,run_num)
        search_plan.append({'country':code,'query':query,'duration':duration})
        try:
          rows=fetch_search(code,key,after,per_country,query=query,duration=duration)
          for row in rows:
            merge_video(videos,row)
            country_video_sets[code].add(row['id'])
          yt_ok+=1
          coverage[code]['last_scan']=started
          coverage[code]['status']='OK — YouTube market'
          coverage[code]['sources']=sorted(set(coverage[code]['sources']+['YouTube localized search']))
          scan_success.add(code)
        except Exception as exc:
          errors.append(error_info('YouTube search',code,exc,key));yt_errors.append(errors[-1]['error'])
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
  yt_count=sum(1 for v in videos.values() if v.get('platform')=='youtube')
  if has_api:
    yt_error=None if not yt_errors else (f'{len(yt_errors)} request(s) failed, e.g. {yt_errors[0]}')
    sources_status['youtube']={'ok':yt_ok>0,'count':yt_count,'error':scrub_secret(yt_error,key) if yt_error else None,'checked_at':now_iso(),'platform':'youtube','kind':'video','enabled':True}
  else:
    sources_status['youtube']={'ok':None if not conf['youtube_enabled'] else False,'count':yt_count,
      'error':'disabled (public-only run)' if not conf['youtube_enabled'] else 'YouTube API key absent',
      'checked_at':now_iso(),'platform':'youtube','kind':'video','enabled':bool(conf['youtube_enabled'])}
  # Other platforms (Bilibili, AcFun, CHZZK, SOOP, Huya, Douyu, ...), each isolated.
  import_error=None
  if source_registry is None:source_registry,import_error=load_source_registry()
  src_videos,lives,src_status,src_errors=run_sources(source_registry,conf,started,import_error)
  sources_status.update(src_status)
  errors.extend(src_errors)
  for row in src_videos:merge_video(videos,row)
  hot_games,hot_status=collect_hot_games(conf,prev,started,fetch_hot_games)
  sources_status['appstore']=hot_status
  if hot_status.get('error') and hot_status.get('enabled'):errors.append({'source':'appstore','country':'GLOBAL','error':hot_status['error']})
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
  # Keep older videos for the 30-day ranking/daily chart (published within 30 days) or short-term discovery
  # (seen within 7 days). They are marked stale: never imply a market is currently trending.
  for old in prev.get('videos',[]):
    if not isinstance(old,dict) or not old.get('id') or old.get('id') in videos:continue
    age=sec_age(old.get('last_seen'))
    if (age is not None and age<7*86400) or is_recent(old,now):
      old['stale']=True
      videos[old['id']]=migrate_video(old)
  new_signals={s['id']:s for s in signals}
  for old in prev.get('signals',[]):
    if old.get('id') not in new_signals and (sec_age(old.get('published_at')) or 1e9)<3*86400:
      old['stale']=True
      new_signals[old['id']]=old
  for code in attempted:
    coverage[code]['videos']=len(country_video_sets[code])
    coverage[code]['signals']=len(country_signal_sets[code])
  sorted_videos=select_videos(videos.values(),int(conf.get('max_videos',1500)),int(conf.get('min_videos_per_platform',150)),now)
  sorted_signals=sorted(new_signals.values(),key=lambda x:x.get('published_at') or '',reverse=True)[:3000]
  sorted_signals.sort(key=lambda x:x.get('stale',False))
  fresh_lives={}
  for lv in lives:
    if lv['id'] not in fresh_lives or lv['viewers']>fresh_lives[lv['id']]['viewers']:fresh_lives[lv['id']]=lv
  # Viewer numbers are not comparable across platforms (Huya/Douyu report popularity "heat" in the millions),
  # so each platform keeps up to min_lives_per_platform slots before the rest is filled by viewers.
  sorted_lives=sorted(fresh_lives.values(),key=lambda x:-(x.get('viewers') or 0))
  sorted_lives=sorted(cap_with_reserve(sorted_lives,max(0,int(conf.get('max_lives',200))),int(conf.get('min_lives_per_platform',30))),key=lambda x:-(x.get('viewers') or 0))
  if int(conf.get('max_lives',200))<=0:sorted_lives=[]
  platform_counts={}
  for v in sorted_videos:platform_counts[v.get('platform')]=platform_counts.get(v.get('platform'),0)+1
  ok_platforms=sorted({x['platform'] for n,x in sources_status.items() if x.get('ok') and x.get('kind') in ('video','live') and n!='youtube'})
  mode='Regional videos + public search signals' if has_api else ('Third-party gaming video results + search signals (unofficial)' if conf.get('invidious_enabled') and conf.get('invidious_instance') else 'Public country search signals only (YouTube API key absent)')
  if ok_platforms:mode+=' + '+', '.join(ok_platforms)
  state={
   'schema':3,'name':'SCOUT Global Country Radar','updated_at':started,'run_number':run_num,
   'mode':mode,
   'has_personal_youtube_key':has_api,'video_views_are_global':True,
   'ranking_rule':'views_desc',
   'genre_keys':list(GENRE_KEYS),
   'regions_supported_by_youtube':len(supported_codes),
   'countries_catalog_total':len(countries),
   'countries_successful_this_run':len(scan_success),
   'countries':list(coverage.values()),'videos':sorted_videos,'signals':sorted_signals,
   'lives':sorted_lives,
   'hot_games':hot_games,
   'daily':daily_views(sorted_videos,now),
   'platform_counts':platform_counts,
   'sources_status':sources_status,
   'youtube_search_plan':search_plan,
   'request_counts':total_requests,'errors':errors[:300],
   'quality_notes':['Country rank is a market-level chart/search observation, not country-specific view count.',
    'YouTube view/like/comment statistics are global totals.',
    'Views are platform totals (play counts) and are not directly comparable across platforms.',
    'Live viewer numbers are a snapshot at scan time; some platforms report a popularity score rather than unique viewers.',
    'Genre and mobile tags are keyword guesses from titles, categories and tags (genres.json).',
    'Google Trends approximate search traffic is not video views.',
    'Human/facecam presence and Shorts format are not visually verified.',
    'No data or unsupported region does not mean there are no gaming trends.'],
   'sources_active':['Google Trends public RSS']*(bool(conf['public_trends'])) + (['YouTube Data API (personal key)'] if has_api else []) + (['Invidious (third-party best effort)'] if conf.get('invidious_enabled') else []) + ok_platforms,
  }
  save_json(STATE_FILE,state)
  serial=json.dumps(state,ensure_ascii=False,separators=(',',':')).replace('</','<\\/')
  atomic_text(BOOTSTRAP,'window.SCOUT_BOOTSTRAP='+serial+';\n')
  save_json(DATA_DIR/'history.json',{'videos':{**{k:v for k,v in previous_observations.items() if sec_age(v.get('time')) is not None and sec_age(v.get('time'))<30*86400},**current_snapshot}})
  status={'run_number':run_num,'regions_scanned':len(scan_success),'videos':len(sorted_videos),'lives':len(sorted_lives),'signals':len(sorted_signals),'errors':len(errors),'mode':state['mode'],
    'sources':{n:x.get('count') if x.get('ok') else ('off' if x.get('ok') is None else 'ERROR') for n,x in sources_status.items()}}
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
