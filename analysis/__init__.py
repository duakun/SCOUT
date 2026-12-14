"""SCOUT offline video analysis (Gemini API, stdlib only).

One call per video returns observed facts; rules.py turns them into two labels used by the #rank
filters: the video kind (creator / gameplay / ad / other) and the game type (Hyper / Hybrid / Casual).
See analysis/CONTRACT.md for the output files read by index.html.
"""
PROMPT_VERSION = 'scout-v4'
CLASSIFIER_VERSION = '2.0'
