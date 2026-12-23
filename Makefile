PY   := .venv/bin/python
# The frozen sidecar only matches the host CPU, so build the .dmg for that arch only.
ARCH := $(if $(filter arm64,$(shell uname -m)),arm64,x64)

.PHONY: dev prod setup clean

setup:
	@test -d .venv || uv venv
	uv pip install -r requirements.txt
	cd electron && npm install

dev: setup
	cd electron && npm start

prod: setup
	uv pip install pyinstaller
	PYTHON=$(PY) ./scripts/build-mac-sidecar.sh
	cd electron && npm run build:mac -- --$(ARCH)
	@echo "DMG ready in electron/dist/"

clean:
	rm -rf build dist electron/dist
