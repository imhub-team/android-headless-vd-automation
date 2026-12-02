# Build the HeadlessVD dex and push the shell helpers to the device.
#
#   make dex        # javac + d8 -> dex/classes.dex
#   make push       # adb push dex + every scripts/*.sh to /data/local/tmp
#   make install    # print the command to run *inside* Termux on the phone
#
# Requires: JDK 17+, Android build-tools (d8), platform android.jar.
#
# Windows: run make from Git Bash or WSL (POSIX shell required); MSYS may rewrite
# /data/local/tmp into a Windows path - in that case pass DEST=//data/local/tmp.
#
# Note: -source/-target 8 (not --release) is required because we compile
# against android.jar via -bootclasspath, which --release forbids.

ANDROID_JAR ?= $(ANDROID_HOME)/platforms/android-34/android.jar
D8          ?= d8
ADB         ?= adb
SERIAL      ?=
DEST        ?= /data/local/tmp
ADB_CMD     := $(ADB) $(if $(SERIAL),-s $(SERIAL),)

SRC     := java/com/example/headless/HeadlessVD.java
OUT     := out
DEX     := dex/classes.dex
SCRIPTS := $(wildcard scripts/*.sh)

.PHONY: all dex push install clean check-jar

all: dex

# Fail fast with a readable message instead of a javac path error.
check-jar:
	@test -f "$(ANDROID_JAR)" || { \
	  echo "error: android.jar not found at $(ANDROID_JAR)"; \
	  echo "       set ANDROID_HOME or pass ANDROID_JAR=/path/to/android.jar"; \
	  exit 1; }

$(OUT)/.stamp: $(SRC)
	mkdir -p $(OUT)
	javac -nowarn -source 8 -target 8 -bootclasspath $(ANDROID_JAR) -d $(OUT) $(SRC)
	touch $@

dex: check-jar $(OUT)/.stamp
	mkdir -p dex
	$(D8) --lib $(ANDROID_JAR) --output dex $(OUT)/com/example/headless/*.class
	@echo "built $(DEX)"

# Only push the files that belong to this project (no wildcard copy on device).
push: dex
	$(ADB_CMD) push $(DEX) $(DEST)/headless.dex
	@for f in $(SCRIPTS); do \
	  echo "push $$f"; \
	  $(ADB_CMD) push "$$f" "$(DEST)/$$(basename $$f)" || exit 1; \
	done

# `adb shell run-as com.termux ...` only works on debuggable Termux builds
# (the GitHub debug APK). F-Droid / Play builds are not debuggable, so the copy
# has to happen inside Termux itself - we only print the command.
install:
	@echo "Run this inside Termux on the phone (not on the host):"
	@echo "  cd ~ && cp /data/local/tmp/*.sh . && cp /data/local/tmp/headless.dex . && chmod 700 *.sh"
	@echo
	@echo "Reason: run-as only works on debuggable Termux builds."

clean:
	rm -rf $(OUT) dex