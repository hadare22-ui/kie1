#!/usr/bin/env bash
# מרכיב את תיקיית הפרסום dist/: המעטפת + content/ + data/ (זה מה שעולה לאחסון).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/make_manifest.py
rm -rf dist && mkdir -p dist
cp site/index.html dist/index.html
cp -r content dist/content
cp -r data dist/data
find dist -name .gitkeep -delete
echo "dist/ נבנה: $(find dist -type f | wc -l) קבצים"
