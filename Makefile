CUSTOMERS ?= 60000

.PHONY: demo build test clean
demo:            ## full run: generate, load, close, late batch, build, report
	python3 run_demo.py --customers $(CUSTOMERS)

build:           ## rebuild the models against the existing warehouse
	dbt build --profiles-dir .

test:            ## python unit tests for ingest and close-period routing
	pytest -q pytests

clean:
	rm -rf warehouse target logs data/raw
