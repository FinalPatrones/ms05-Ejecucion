# Calidad de ms05 en local. Lo mismo corre en GitHub Actions en los PR hacia
# main (.github/workflows/calidad.yml).
#   make calidad       compileall + Ruff + Pylint + pruebas con cobertura >= 80 %
#   make lint          solo compilación y linters (Ruff + Pylint)
#   make pruebas       pruebas con cobertura
#   make integracion   colección Postman contra un ms05 ya levantado (MS05_URL)

PY ?= python
MS05_URL ?= http://localhost:8105

.PHONY: calidad lint compile ruff pylint pruebas integracion

calidad: lint pruebas

lint: compile ruff pylint

compile:
	$(PY) -m compileall -q config ejecucion

ruff:
	$(PY) -m ruff check .

pylint:
	$(PY) -m pylint config ejecucion --ignore=tests,migrations

pruebas:
	$(PY) -m coverage run manage.py test
	$(PY) -m coverage report

integracion:
	npx -y newman run postman/ms05-ejecucion.postman_collection.json -e postman/local.postman_environment.json \
		--env-var baseUrl=$(MS05_URL)
