# Build the HeadlessVD dex and install the shell helpers.
#
#   make dex            # javac + d8 -> dex/classes.dex
#   make push           # adb push scripts + dex to /data/local/tmp
#   make install        # copy them into Termux $HOME
#
# Requires: JDK 17+, Android build-tools (d8), platform android.jar.

ANDROID_JAR ?= $(ANDROID_HOME)/platforms/android-34/android.jar
D8          ?= d8
ADB         ?= adb
SERIAL      ?=
ADB_CMD     := $(ADB) $(if $(SERIAL),-s $(SERIAL),)

SRC   := java/com/example/headless/HeadlessVD.java
OUT   := out
DEX   := dex/classes.dex

.PHONY: all dex push install clean

all: dex

$(OUT)/.stamp: $(SRC)
	mkdir -p $(OUT)
	javac -nowarn -source 8 -target 8 -bootclasspath $(ANDROID_JAR) -d $(OUT) $(SRC)
	touch $@

dex: $(OUT)/.stamp
	mkdir -p dex
	$(D8) --lib $(ANDROID_JAR) --output dex $(OUT)/com/example/headless/*.class
	@echo "built $(DEX)"

push: dex
	$(ADB_CMD) push $(DEX) /data/local/tmp/headless.dex
	$(ADB_CMD) push scripts/vd_start.sh /data/local/tmp/vd_start.sh
	$(ADB_CMD) push scripts/shot.sh /data/local/tmp/shot.sh
	$(ADB_CMD) push scripts/ocr_panel.sh /data/local/tmp/ocr_panel.sh
	$(ADB_CMD) push scripts/main_audio.sh /data/local/tmp/main_audio.sh
	$(ADB_CMD) push scripts/comment_guard.sh /data/local/tmp/comment_guard.sh
	$(ADB_CMD) push scripts/auto_pool.sh /data/local/tmp/auto_pool.sh

install: push
	$(ADB_CMD) shell run-as com.termux sh -c \
	  'cp /data/local/tmp/*.sh files/home/ 2>/dev/null; cp /data/local/tmp/headless.dex files/home/ 2>/dev/null; chmod 700 files/home/*.sh'

clean:
	rm -rf $(OUT) dex