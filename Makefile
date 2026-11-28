# Analysis and report entry points. Simulation and builds live in scripts/.
#   make report          -> build/report/report.pdf (host Python 3.10-3.13 + TeX)
#   make report-docker   -> the same inside the pinned cs263-report image
#   make report-draft    -> report-docker, allowing campaigns with pending runs
# Data root: $CS263_DATA (absolute), or the repository root when unset.
PYTHON ?= python3
VENV   := .venv
PY     := $(VENV)/bin/python
REPORT_IMAGE ?= cs263-report:texlive2023-py312
REPORT_FLAGS ?=
DATA   := $(if $(CS263_DATA),$(CS263_DATA),$(CURDIR))
LATEXMK := latexmk -pdf -cd -interaction=nonstopmode -halt-on-error -outdir=../build/report report/report.tex

.PHONY: report report-assets report-docker report-draft report-image clean-report

$(VENV)/.requirements-installed: analysis/requirements.txt
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --quiet -r analysis/requirements.txt
	touch $@

report-assets: $(VENV)/.requirements-installed
	$(PY) analysis/report_assets.py $(REPORT_FLAGS)

report: report-assets
	$(LATEXMK)
	@echo "report: build/report/report.pdf"

report-image:
	docker build -f docker/report/Dockerfile -t $(REPORT_IMAGE) analysis

report-docker:
	docker run --rm --user "$$(id -u):$$(id -g)" -e HOME=/tmp -e CS263_DATA=$(DATA) \
	  -v "$(CURDIR)":/work -v "$(DATA)":"$(DATA)":ro -w /work $(REPORT_IMAGE) \
	  sh -c 'python analysis/report_assets.py $(REPORT_FLAGS) && $(LATEXMK)'
	@echo "report: build/report/report.pdf"

report-draft:
	$(MAKE) report-docker REPORT_FLAGS=--draft

clean-report:
	rm -rf build/report
