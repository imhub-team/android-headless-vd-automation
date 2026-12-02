# Android Headless VirtualDisplay Automation

鍦?**涓?Root** 鐨?Android 鎵嬫満涓婏紝鐢?`Termux + Shizuku(rish) + app_process` 鍋?*鍚庡彴绂诲睆鑷姩鍖?*锛?鍒涘缓涓€涓敤鎴风湅涓嶈鐨勮櫄鎷熷睆锛屾妸鐩爣 App 鎷夊埌璇ュ睆杩愯銆佽嚜鍔ㄦ粦鍔ㄣ€佹姄甯у彇璇侊紝涓诲睆瀹屽叏涓嶅彈鎵撴壈銆?
> Background automation on a non-rooted Android phone using a headless VirtualDisplay
> created from `app_process` (shell uid) plus a Termux/Shizuku task-pool scheduler.

---

## 瀹冭兘鍋氫粈涔?
- **闆堕伄鎸?*锛氳櫄鎷熷睆涓嶅湪涓诲睆涓婄粯鍒朵换浣曟偓娴獥锛堝尯鍒簬 `overlay_display_devices` 鐨?妯℃嫙鍓睆"锛岄偅涓細鐩栧睆锛?- **涓诲睆浼樺厛**锛氫綘鏈変簨瑕佺敤鎵嬫満鏃讹紝鑴氭湰鑷姩璁╀綅锛涘悓涓€涓?App 姝ｅ湪涓诲睆鐢ㄦ椂锛?*缁濅笉 force-stop**
- **浠诲姟姹犺皟搴?*锛氬彲閰嶇疆澶氫釜 App锛屾寜浼樺厛绾?/ 閰嶉 / 鍐峰嵈鑷姩杞浆
- **闊抽璺熼殢**锛氬壇灞忎笂鐨?App 琚?`PLAY_AUDIO=ignore` 闈欓煶锛岃缁欎富灞忕殑 App 鎭㈠ `allow`
- **鎴浘鍙栬瘉**锛氬洜涓烘垜浠嚜宸辨寔鏈夎櫄鎷熷睆鐨?`Surface`锛屽彲浠ラ殢鏃舵妸褰撳墠甯у瓨鎴?JPEG锛坄screencap -d` 瀵硅櫄鎷熷睆鏄細琚郴缁熸嫆缁濈殑锛?- **鏂囧瓧鍙栬瘉**锛氳瘎璁哄尯绛夌櫧搴曠晫闈㈢敤 Tesseract 璇绘枃瀛楋紙鍙€夛級
- **瀹氭椂杩愯**锛歚crond`锛坮unit 鎵樼锛? `termux-wake-lock`

## 鏋舵瀯

```
鈹屸攢鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€ Termux 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹?鈹? crond (runit supervised)                                      鈹?鈹?   鈹斺攢 auto_pool.sh  鈹€鈹€ 浠诲姟姹犺皟搴?                             鈹?鈹?         鈹?                                                    鈹?鈹?         鈹溾攢 main_audio.sh   鍒ゆ柇涓诲睆鏄惁鍦ㄧ敤澹伴煶               鈹?鈹?         鈹溾攢 shot.sh / ocr_panel.sh   鎶撳抚 / OCR 鍙栬瘉           鈹?鈹?         鈹斺攢 vd_start.sh  鈹€鈹€ 鍚姩 HeadlessVD                    鈹?鈹斺攢鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹攢鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹?                        鈹? rish (Shizuku, uid=2000 shell)
                        鈻?        app_process  com.example.headless.HeadlessVD
            鈹? DisplayManager.createVirtualDisplay(...)
            鈹? ImageReader 甯?鈫?鎸夐渶鍐?/data/local/tmp/vd_shot.jpg
            鈻?        Display N (headless, FLAG_OWN_CONTENT_ONLY)
            鈻? am start --display N / input -d N
            鈹?     鐩爣 App锛堟姈闊?/ B绔?/ 鈥︼級
```

## 缁勪欢

| 鏂囦欢 | 浣滅敤 |
|---|---|
| `java/com/example/headless/HeadlessVD.java` | 鍒涘缓鏃犵晫闈㈣櫄鎷熷睆 + 鎸夐渶鎶撳抚瀛?JPEG |
| `scripts/vd_start.sh` | 缂栬瘧浜х墿鍚姩鍣紙娓呯悊鎺у埗鏂囦欢 鈫?setsid 鎷夎捣 鈫?鎶ュ憡 displayId锛墊
| `scripts/auto_pool.sh` | **涓昏皟搴﹀櫒**锛氫换鍔℃睜 / 涓诲睆浜掓枼 / 閰嶉 / 鍐峰嵈 / 闊抽璺熼殢 |
| `scripts/auto_dual.sh` | 鍙?App 鐗堣皟搴﹀櫒锛坅uto_pool 鐨勭簿绠€鍓嶈韩锛墊
| `scripts/auto_douyin_vd.sh` | 鍗?App锛堟姈闊筹級鐗?+ 涓诲睆鐢ㄥ０閬胯 |
| `scripts/main_audio.sh` | 瑙ｆ瀽 `dumpsys audio` 鐒︾偣鏍堬紝鍒ゆ柇涓诲睆鏄惁鍦ㄦ斁澹伴煶 |
| `scripts/shot.sh` | 鎶撲竴甯у瓨鎴愬甫鏃堕棿鎴崇殑璇佹嵁鍥?|
| `scripts/prep.py` | 鍥惧儚棰勫鐞嗭紙瑁佸壀鍙充晶鏁板瓧鍒楋紝渚?OCR/璋冨弬鐢級|

## 蹇€熷紑濮?
### 1. 鎵嬫満绔噯澶?
```bash
# Termux锛圙itHub 鐗堬紝debug 鏋勫缓锛屾墠鑳借 run-as 椹卞姩锛?pkg install -y cronie termux-services tesseract python python-pillow libc++ curl

# Shizuku锛氱敤 adb 鍚姩鍏?native starter锛堟棤闇€ root锛?adb shell "$(pm path moe.shizuku.privileged.api | sed 's/package://;s/base.apk/lib\/arm64\/libshizuku.so/')"
```

鎶?`rish` 涓?`rish_shizuku.dex` 鏀捐繘 `$HOME`锛宍rish_shizuku.dex` 闇€瑕?`chmod 400`锛圓ndroid 14+ 瑕佹眰锛夈€?
### 2. 缂栬瘧 HeadlessVD

```bash
export ANDROID_JAR=$ANDROID_HOME/platforms/android-34/android.jar
javac -nowarn -source 8 -target 8 -bootclasspath $ANDROID_JAR \
      -d out java/com/example/headless/HeadlessVD.java
d8 --lib $ANDROID_JAR --output dex out/com/example/headless/*.class
adb push dex/classes.dex /data/local/tmp/headless.dex
```

### 3. 閮ㄧ讲鑴氭湰

```bash
adb push scripts/*.sh /data/local/tmp/
adb shell run-as com.termux sh -c \
  'cp /data/local/tmp/*.sh files/home/ && chmod 700 files/home/*.sh'
```

### 4. 閰嶇疆浠诲姟姹?
缂栬緫 `scripts/auto_pool.sh` 椤堕儴鐨?`TASK_POOL`锛?
```bash
# 鍖呭悕|浼樺厛绾?灏?楂?|鍗曡疆姝ユ暟閰嶉|鍐峰嵈绉掓暟|鏉冮檺淇濋殰(1/0)
TASK_POOL=(
  "com.ss.android.ugc.aweme|10|40|120|0"
  "tv.danmaku.bili|20|30|180|1"
)
```

闇€瑕佸脊鏉冮檺妗嗙殑 App锛堜緥濡?B 绔欙級鎶婄 5 涓瓧娈佃涓?`1`锛岃剼鏈垏杩囧幓鍓嶄細鍏?`pm grant` 涓€鏁村杩愯鏃舵潈闄愨€斺€斿惁鍒欓娆″惎鍔ㄤ細鎶?`com.android.permissioncontroller` 寮瑰埌涓诲睆銆?
### 5. 瀹氭椂

```bash
crontab -l   # */5 * * * * /data/data/com.termux/files/usr/bin/bash $HOME/auto_pool.sh >> $HOME/pool_cron.log 2>&1
sv up crond  # termux-services 鎵樼锛岃繘绋嬫寕浜嗚嚜鍔ㄩ噸鍚?termux-wake-lock
```

## 鍏抽敭瀹炵幇缁嗚妭锛堣俯杩囩殑鍧戯級

1. **`DisplayManagerGlobal.createVirtualDisplay` 鍦?Android 15 涓婄鍚嶅彉浜?*
   鈫?鏀圭敤 `DisplayManager` 鐨?6 鍙傞噸杞斤細`createVirtualDisplay(name,w,h,dpi,surface,flags)`銆?2. **`SecurityException: packageName must match the calling uid`**
   鈫?鐢?`ContextWrapper` 鎶婂寘鍚嶄吉瑁呮垚 `com.android.shell`锛坲id 2000 纭疄鎷ユ湁瀹冿級銆?3. **`ActivityThread.systemMain()` 鎶?`Can't create handler ... Looper`**
   鈫?鍏?`Looper.prepareMainLooper()`銆?4. **`screencap -d <id>` 瀵硅櫄鎷熷睆杩斿洖 `Status: -2`**
   鈫?鏃犺В锛屼絾鎴戜滑鐨勮櫄鎷熷睆 `Surface` 褰掕嚜宸辨墍鏈夛紝鐩存帴浠?`ImageReader` 鍙栧抚瀛?JPEG 鍙嶈€屾洿濂姐€?5. **`/data/local/tmp` 涓嬫帶鍒舵枃浠跺睘涓绘槸 `shell`锛孴ermux 鍒犱笉鎺?*
   鈫?`vd_stop.req` 娈嬬暀浼氬鑷存柊铏氭嫙灞?绉掗€€"锛屾墍鏈夋帶鍒舵枃浠舵搷浣滈兘蹇呴』璧?`rish`銆?6. **鍓睆涓婄殑 App 閫氬父娌℃湁闊抽鐒︾偣**锛宍PlaybackState` 甯告槸 `STOPPED`锛涘０闊充細浠庝富灞忔壃澹板櫒鐩存帴澶栨斁
   鈫?鐢?`PLAY_AUDIO=ignore` 闈欓煶锛岀敤 `TAKE_AUDIO_FOCUS` 鍦ㄩ儴鍒?ROM 涓婃棤鏁堬紙MagicOS 瀹炴祴鏃犳晥锛夈€?7. **`overlay_display_devices`锛堟ā鎷熷壇灞忥級浼氱洊浣忎富灞?*锛屼笉鏄湡姝ｇ殑鍚庡彴
   鈫?杩欏氨鏄负浠€涔堟湰椤圭洰瑕佺敤 `app_process` 鑷繁寤烘棤鐣岄潰铏氭嫙灞忋€?
## 宸茬煡闄愬埗

- **Shizuku 闈?root 鏃犳硶鑷惎鍔?*锛氭墜鏈洪噸鍚垨杩涚▼琚潃鍚庯紝蹇呴』鐢?adb 閲嶆柊鎷夎捣涓€娆?- 鍓睆 App 鏃犳硶鑾峰緱闊抽锛坄PLAY_AUDIO=ignore` 鏄埢鎰忎负涔嬶級
- 閮ㄥ垎 App锛堝 B 绔欙級棣栨鍚姩浼氬脊鏉冮檺妗嗭紝蹇呴』鎻愬墠 `pm grant`
- `uiautomator dump` 鍙兘 dump 榛樿灞忥紝铏氭嫙灞忎笂鐨勮妭鐐规爲鎷夸笉鍒?鈫?鐢ㄦ姄甯?+ OCR 鏇夸唬

## License

MIT