# Xboard Revival - common tasks.   make generate | check | test | test-gui | web
PY ?= python3
TKPY ?= $(PY)

generate:
	$(PY) codegen/generate.py

check:
	$(PY) codegen/generate.py --check

test: check
	$(PY) -m unittest discover -s python/tests -v
	node --test js/test/*.test.mjs

test-gui:
	$(TKPY) -m unittest python/tests/test_gui_tk.py -v

test-web:
	$(PY) web/serve.py 8061 --no-browser & sleep 1; $(PY) tests/web_e2e.py; kill %1

web:
	$(PY) web/serve.py

.PHONY: generate check test test-gui test-web web
