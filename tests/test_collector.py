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
       fetch_trends=lambda c:s.parse_google_trends_rss(RSS,c),api_key='')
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
      fetch_regions=lambda key:{'US','VN'},fetch_chart=lambda c,key,maxresults:[s.parse_youtube_video(make_video(),c,4 if c=='US' else 1)],api_key='PERSONAL_KEY_TEST')
    self.assertEqual(len(obj['videos']),1)
    self.assertEqual(obj['videos'][0]['market_count'],2)
    self.assertEqual(obj['videos'][0]['market_ranks']['VN'],1)
    self.assertEqual(obj['countries_successful_this_run'],2)
    self.assertTrue(obj['video_views_are_global'])

if __name__=='__main__':unittest.main()
