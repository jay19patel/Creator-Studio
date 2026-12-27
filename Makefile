PY   := .venv/bin/python
# The frozen sidecar only matches the host CPU, so build the .dmg for that arch only.
ARCH := $(if $(filter arm64,$(shell uname -m)),arm64,x64)

.PHONY: dev prod setup voice clean

setup:
	@test -d .venv || uv venv
	uv pip install -r requirements.txt
	cd electron && npm install

# The natural voice (Chatterbox) runs in its own venv: torch is too heavy for the app's sidecar.
# setuptools: its watermarker still imports pkg_resources.
VOICE_VENV := $(HOME)/chatterbox-venv
voice:
	@test -x $(VOICE_VENV)/bin/python || uv venv --python 3.11 $(VOICE_VENV)
	uv pip install --python $(VOICE_VENV)/bin/python chatterbox-tts==0.1.7 "setuptools<80"

dev: setup
	cd electron && npm start

prod: setup
	uv pip install pyinstaller
	PYTHON=$(PY) ./scripts/build-mac-sidecar.sh
	cd electron && npm run build:mac -- --$(ARCH)
	@echo "DMG ready in electron/dist/"

clean:
	rm -rf build dist electron/dist
