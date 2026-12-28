# 베트남 트레이닝 — 안드로이드 앱

`https://badyst83-cmyk7.github.io/vn-studio/` 를 WebView로 감싼 앱입니다.
앱 안에 웹 페이지를 복사해 두지 않고 항상 원격 주소를 불러오므로,
**웹을 고치면 앱을 다시 설치하지 않아도 다음 실행부터 반영**됩니다.

| 항목 | 값 |
|---|---|
| 패키지 | `com.klba.vnstudio` |
| 앱 이름 | 베트남 트레이닝 |
| 버전 | 1.1.3 (versionCode 5) |
| minSdk / targetSdk | 24 / 34 |
| 권한 | `INTERNET`, `RECORD_AUDIO`, `MODIFY_AUDIO_SETTINGS`, `POST_NOTIFICATIONS`, `USE_EXACT_ALARM`/`SCHEDULE_EXACT_ALARM`(≤32), `USE_FULL_SCREEN_INTENT`, `VIBRATE`, `WAKE_LOCK`, `RECEIVE_BOOT_COMPLETED`, `WRITE_EXTERNAL_STORAGE`(≤28, 앨범 저장용) |

## 앱이 하는 일
- `MainActivity` — WebView 설정(JS·localStorage·DB·음성 자동재생), 마이크 권한 중계, 링크 처리, 뒤로가기
- 마이크: `WebChromeClient.onPermissionRequest` 에서 `RESOURCE_AUDIO_CAPTURE` 를 받으면
  `RECORD_AUDIO` 런타임 권한을 확인하고 `request.grant(...)` 한다 → 웹의 발음 채점(getUserMedia)이 그대로 동작
- 링크: `badyst83-cmyk7.github.io`·`vn-studio-api.vercel.app` 은 앱 안에서,
  그 밖의 도메인(유튜브·번역·챗지피티 등)은 외부 앱/브라우저로 넘긴다
- 오프라인: 첫 화면 로드가 실패하면 "인터넷에 연결되어 있지 않아요 / 다시 시도" 화면
- 📞 전화 과외 알람(v1.1.0): 웹앱이 `window.VnAlarmBridge` 로 알람 스케줄을 넘긴다
  - `TutorAlarmBridge` — `setTutorAlarmSchedule(json)`, `cancelTutorAlarms()`, `scheduleTestAlarm(seconds)`, `getTutorAlarmStatus()`
  - `TutorAlarmScheduler` — 요일(0=일~6=토)·시간을 SharedPreferences 에 저장하고 AlarmManager 로 다음 약속 시각 한 번을 예약(정확한 알람이 막혀 있으면 `setAndAllowWhileIdle` 로 대체)
  - `TutorAlarmReceiver` — 고우선순위 알림 채널 + FullScreenIntent 로 전화 수신 화면을 띄우고 다음 회차를 다시 예약
  - `TutorBootReceiver` — 재부팅·앱 업데이트·시간대 변경 뒤 알람 복원
  - 알람·알림을 누르면 `MainActivity` 가 `https://badyst83-cmyk7.github.io/vn-studio/?call=linh` 을 열어 전화 수신 화면을 바로 보여준다
- 🖼️ 이미지 앨범 저장(v1.1.2): 웹앱의 `📥 이미지 앨범 저장` 이 `window.VnAndroid.saveImage(dataUrl, fileName)` 를 호출한다
  - `VnAndroidBridge` — `saveImage(dataUrl, fileName)` (data:image/png;base64 → PNG)
  - `MainActivity` — Android 10+ 는 `MediaStore.Images.Media` (`Pictures/베트남가수만들기`, `IS_PENDING` 사용), Android 9 이하는 `Pictures/베트남가수만들기` 폴더 + 미디어 스캔(저장 권한 요청)
  - `DownloadListener` — `data:`/`blob:` URL 로 들어오는 다운로드도 앨범에 저장한다(blob 은 페이지에서 fetch→dataURL 로 바꿔 브리지로 넘김)
- 📤 이미지 공유(v1.1.3): 웹앱의 `이미지 공유 (카카오톡·다른 앱)` 이 `window.VnAndroid.shareImage(dataUrl, fileName)` 를 호출한다
  - `VnAndroidBridge` — `shareImage(dataUrl, fileName)` (boolean 반환)
  - `MainActivity.shareImageDataUrl` — base64 PNG 를 `getCacheDir()/shared_images/` 에 저장 → `FileProvider`(`com.klba.vnstudio.fileprovider`, `res/xml/file_paths.xml` 의 `cache-path shared_images/`)로 `content://` URI 생성 → `Intent.ACTION_SEND`(`image/png`, `EXTRA_STREAM`, `FLAG_GRANT_READ_URI_PERMISSION`) + `Intent.createChooser(..., "이미지 공유 (카카오톡·다른 앱)")`
  - 의존성: `androidx.core:core:1.13.1` (FileProvider) — v1.1.3 부터 APK 크기가 약 1.5MB

## 빌드
```sh
cd android
./gradlew assembleRelease      # → app/build/outputs/apk/release/vn-studio-release.apk
```
`local.properties` 의 `sdk.dir`(또는 `ANDROID_HOME`)이 필요합니다.
GitHub Actions(`.github/workflows/build-apk.yml`)에서도 같은 명령으로 빌드합니다.

## 서명 키
`keystore/vn-studio-release.p12` + `keystore.properties` 를 저장소에 함께 두었습니다
(공개 저장소이므로 누구나 읽을 수 있는 값입니다 — 계정이나 서비스 접근 권한과는 무관하고,
이 앱의 업데이트 서명 일관성만을 위한 키입니다).
**이 키로 서명된 APK만 기존 설치 위에 업데이트로 설치됩니다.** 키를 잃거나 바꾸면
사용자는 앱을 지우고 다시 설치해야 합니다.
나중에 키를 비공개로 돌리고 싶으면 저장소 Settings → Secrets 에 키를 넣고
워크플로에서 `keystore.properties` 를 만들어 쓰도록 바꾸면 됩니다.

## 아이콘
`tools/make_icons.py` — 웹 아이콘(`../icons/icon-512.png`)에서 마이크·VN 그림만 뽑아
밀도별 `ic_launcher` / 적응형 아이콘(`mipmap-anydpi-v26`)을 만듭니다.
```sh
python3 android/tools/make_icons.py
```
