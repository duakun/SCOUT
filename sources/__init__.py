"""SCOUT data-source adapters (stdlib only).

Every registry entry exposes:
  KIND: 'video' | 'live'
  PLATFORM: str
  fetch(config: dict) -> list[dict]   # network; raises on failure
  parse(payload) -> list[dict]        # pure; payload = decoded JSON
"""
from . import acfun, bilibili, chzzk, douyu, huya, soop

ALL = {
  'bilibili': bilibili,
  'acfun': acfun,
  'chzzk': chzzk,
  'chzzk_live': chzzk.live,
  'soop': soop,
  'huya': huya,
  'douyu': douyu,
}

VIDEO = {k: v for k, v in ALL.items() if v.KIND == 'video'}
LIVE = {k: v for k, v in ALL.items() if v.KIND == 'live'}

__all__ = ['ALL', 'VIDEO', 'LIVE']
