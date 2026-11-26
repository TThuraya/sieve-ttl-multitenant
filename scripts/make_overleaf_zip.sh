#!/bin/bash
# Regenerate figures/numbers, compile-check, and package paper/ for Overleaf -> paper/sieve_report_overleaf.zip
set -e
cd "$(dirname "$0")/.."
.venv/bin/python scripts/paper_figs.py > /dev/null
(cd paper && tectonic -X compile main.tex > /dev/null 2>&1 && echo "compiled paper/main.pdf")
cd paper && rm -f sieve_report_overleaf.zip
zip -q -r sieve_report_overleaf.zip main.tex references.bib figures/*.pdf generated/*.tex README_OVERLEAF.txt
unzip -l sieve_report_overleaf.zip | tail -1
