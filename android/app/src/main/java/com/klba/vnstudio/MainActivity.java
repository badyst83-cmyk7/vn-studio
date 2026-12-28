package com.klba.vnstudio;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.media.MediaScannerConnection;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.webkit.DownloadListener;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import androidx.core.content.FileProvider;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * 베트남 트레이닝 - WebView 껍데기 액티비티.
 *
 * 웹앱(https://badyst83-cmyk7.github.io/vn-studio/)을 그대로 띄우므로
 * 웹/서버를 고치면 앱을 다시 설치하지 않아도 다음 실행부터 자동 반영된다.
 */
public class MainActivity extends Activity {

    /** 앱이 감싸는 웹앱 주소 */
    private static final String HOME_URL = "https://badyst83-cmyk7.github.io/vn-studio/";
    /** 앱 안에서 그대로 열어야 하는 호스트 (나머지는 외부 브라우저/앱으로 넘긴다) */
    private static final String HOST_APP = "badyst83-cmyk7.github.io";
    private static final String HOST_API = "vn-studio-api.vercel.app";

    private static final int REQ_RECORD_AUDIO = 4201;
    private static final int REQ_POST_NOTIFICATIONS = 4202;
    private static final int REQ_WRITE_STORAGE = 4203;

    /** 🖼️ '📥 이미지 앨범 저장' 사진 폴더 (Pictures/베트남가수만들기) — 2026-12-28 v1.1.2 */
    private static final String ALBUM_DIR = "베트남가수만들기";

    /** 📞 전화 과외 알람에서 앱을 열 때 쓰는 액션·엑스트라·주소 (2026-12-27 v1.1.0) */
    static final String ACTION_TUTOR_CALL = "com.klba.vnstudio.action.OPEN_TUTOR_CALL";
    static final String EXTRA_TUTOR_CALL = "tutor_call";
    private static final String CALL_URL = HOME_URL + "?call=linh";

    private WebView webView;
    /** 마이크 권한을 기다리는 중인 웹 요청 (권한 허용 후 이어서 승인한다) */
    private PermissionRequest pendingAudioRequest;
    /** 🖼️ window.VnAndroid.saveImage 브리지 (2026-12-28 v1.1.2) */
    private VnAndroidBridge vnAndroidBridge;
    /** Android 9 이하에서 저장 권한을 기다리는 이미지 */
    private byte[] pendingSaveBytes;
    private String pendingSaveName;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#EEF1FF"));
        configureWebView(webView);
        // 📞 린 선생님 전화 과외 알람 브리지 (window.VnAlarmBridge)
        webView.addJavascriptInterface(new TutorAlarmBridge(this), "VnAlarmBridge");
        // 🖼️ 이미지 앨범 저장 브리지 (window.VnAndroid.saveImage) — 2026-12-28 v1.1.2
        vnAndroidBridge = new VnAndroidBridge(this);
        webView.addJavascriptInterface(vnAndroidBridge, "VnAndroid");
        setContentView(webView);

        boolean fromCall = isTutorCallIntent(getIntent());
        if (fromCall) {
            TutorAlarmReceiver.cancelNotification(this);
        }
        if (savedInstanceState != null) {
            if (webView.restoreState(savedInstanceState) == null) {
                if (fromCall) loadTutorCall(); else loadHome();
            }
        } else {
            if (fromCall) loadTutorCall(); else loadHome();
        }
        if (fromCall && savedInstanceState != null && webView.getUrl() != null && !webView.getUrl().contains("call=linh")) {
            loadTutorCall();
        }
    }

    private void loadHome() {
        webView.loadUrl(HOME_URL);
    }

    /** 📞 전화 과외 수신 화면(?call=linh)을 바로 띄운다. */
    private void loadTutorCall() {
        if (webView != null) {
            webView.loadUrl(CALL_URL);
        }
    }

    private boolean isTutorCallIntent(Intent intent) {
        if (intent == null) return false;
        if (ACTION_TUTOR_CALL.equals(intent.getAction())) return true;
        if (intent.getBooleanExtra(EXTRA_TUTOR_CALL, false)) return true;
        Uri data = intent.getData();
        return data != null && data.toString() != null && data.toString().contains("call=linh");
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (isTutorCallIntent(intent)) {
            TutorAlarmReceiver.cancelNotification(this);
            loadTutorCall();
        }
    }

    /** Android 13+ 알림 권한이 없으면 요청한다(전화 알람을 띄우려면 필요). */
    void ensureTutorAlarmPermissions() {
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_POST_NOTIFICATIONS);
            }
        }
    }

    // ---------------------------------------------------------------- WebView 설정

    private void configureWebView(WebView view) {
        WebSettings s = view.getSettings();

        // 웹앱이 자바스크립트로 그려지므로 필수
        s.setJavaScriptEnabled(true);
        // localStorage 로그인 유지 (필수)
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        // 사용자 제스처 없이도 음성/영상 재생 (원어민 음성 자동 재생)
        s.setMediaPlaybackRequiresUserGesture(false);

        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);

        // 앱은 https만 쓴다
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);

        s.setUserAgentString(s.getUserAgentString() + " VNStudioApp/1.3");

        view.setWebViewClient(new VnWebViewClient());
        view.setWebChromeClient(new VnChromeClient());
        view.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimeType, long contentLength) {
                // data:/blob: URL(요약 카드 PNG)은 갤러리에 저장, 나머지 링크는 외부 앱으로 (v1.1.2)
                handleDownload(url, contentDisposition);
            }
        });

        view.setOverScrollMode(WebView.OVER_SCROLL_NEVER);
    }

    // ---------------------------------------------------------------- 페이지 이동 규칙

    /** 앱 안에서 열어야 하는 주소인지 (우리 웹앱 + 우리 백엔드) */
    private boolean isInternalAppUrl(Uri uri) {
        if (uri == null) return true;
        String scheme = uri.getScheme();
        if (scheme == null) return true;
        scheme = scheme.toLowerCase(Locale.ROOT);
        if (!scheme.equals("http") && !scheme.equals("https")) {
            return false; // intent:, tel:, mailto: 등은 외부 앱으로
        }
        String host = uri.getHost();
        if (host == null) return false;
        host = host.toLowerCase(Locale.ROOT);
        return matchesHost(host, HOST_APP) || matchesHost(host, HOST_API);
    }

    private boolean matchesHost(String host, String base) {
        return host.equals(base) || host.endsWith("." + base);
    }

    /** 외부 앱/브라우저로 넘긴다 (유튜브·번역·챗지피티 등) */
    private void openExternally(Uri uri) {
        try {
            Intent intent = new Intent(Intent.ACTION_VIEW, uri);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(intent);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "이 링크를 열 수 있는 앱이 없어요.", Toast.LENGTH_SHORT).show();
        }
    }

    private class VnWebViewClient extends WebViewClient {

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (isInternalAppUrl(uri)) {
                return false; // WebView 안에서 이동
            }
            openExternally(uri);
            return true;
        }

        @SuppressWarnings("deprecation")
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, String url) {
            Uri uri = Uri.parse(url);
            if (isInternalAppUrl(uri)) {
                return false;
            }
            openExternally(uri);
            return true;
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) {
                showOfflinePage();
            }
        }

        @SuppressWarnings("deprecation")
        @Override
        public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {
            // API 23 이하 호환용 (minSdk 24 이지만 안전하게 남겨 둔다)
            if (failingUrl != null && failingUrl.equals(view.getUrl())) {
                showOfflinePage();
            }
        }
    }

    /** 인터넷이 없을 때 보여 줄 간단한 안내 화면 */
    private void showOfflinePage() {
        if (isFinishing()) return;
        String html = "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
                + "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1,viewport-fit=cover\">"
                + "<style>"
                + "html,body{margin:0;height:100%}"
                + "body{display:flex;flex-direction:column;align-items:center;justify-content:center;"
                + "background:#f6f3ed;color:#1c1917;font-family:system-ui,-apple-system,'Apple SD Gothic Neo',sans-serif;"
                + "text-align:center;padding:24px;box-sizing:border-box}"
                + "h1{font-size:18px;margin:0 0 10px}"
                + "p{color:#6b645c;font-size:14px;line-height:1.65;margin:0 0 22px}"
                + "a{display:inline-block;background:#c82820;color:#fff;text-decoration:none;"
                + "padding:13px 26px;border-radius:999px;font-size:14px;font-weight:700}"
                + "@media (prefers-color-scheme:dark){body{background:#141312;color:#f5f2eb}"
                + "p{color:#a8a095}}"
                + "</style></head><body>"
                + "<h1>인터넷에 연결되어 있지 않아요</h1>"
                + "<p>Wi-Fi나 데이터 연결을 확인한 뒤<br>다시 시도해 주세요.</p>"
                + "<a href=\"" + HOME_URL + "\">다시 시도</a>"
                + "</body></html>";
        webView.loadDataWithBaseURL(HOME_URL, html, "text/html", "utf-8", null);
    }

    // ---------------------------------------------------------------- 마이크 권한

    private class VnChromeClient extends WebChromeClient {

        @Override
        public void onPermissionRequest(final PermissionRequest request) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    List<String> audioResources = new ArrayList<>();
                    for (String resource : request.getResources()) {
                        if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(resource)) {
                            audioResources.add(resource);
                        }
                    }

                    // 마이크 요청이 아니면(카메라 등) 허용하지 않는다
                    if (audioResources.isEmpty()) {
                        request.deny();
                        return;
                    }

                    if (hasRecordAudioPermission()) {
                        request.grant(audioResources.toArray(new String[0]));
                        return;
                    }

                    // 이전에 대기 중이던 요청이 있으면 정리
                    if (pendingAudioRequest != null && pendingAudioRequest != request) {
                        try {
                            pendingAudioRequest.deny();
                        } catch (Exception ignored) {
                        }
                    }
                    pendingAudioRequest = request;
                    requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_RECORD_AUDIO);
                }
            });
        }

        @Override
        public void onPermissionRequestCanceled(PermissionRequest request) {
            if (pendingAudioRequest == request) {
                pendingAudioRequest = null;
            }
        }
    }

    private boolean hasRecordAudioPermission() {
        return checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        if (requestCode == REQ_RECORD_AUDIO) {
            PermissionRequest request = pendingAudioRequest;
            pendingAudioRequest = null;
            if (request == null) {
                return;
            }
            boolean granted = grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            if (granted) {
                request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            } else {
                request.deny();
                Toast.makeText(this, "마이크 권한을 허용해야 발음 채점을 할 수 있어요.", Toast.LENGTH_LONG).show();
            }
            return;
        }
        if (requestCode == REQ_POST_NOTIFICATIONS) {
            boolean granted = grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            if (!granted) {
                Toast.makeText(this, "알림 권한을 허용해야 전화 과외 알람이 떠요. (설정 → 앱 → 베트남 트레이닝 → 알림)", Toast.LENGTH_LONG).show();
            }
            refreshTutorAlarmUi();
            return;
        }
        if (requestCode == REQ_WRITE_STORAGE) {
            boolean granted = grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            byte[] bytes = pendingSaveBytes;
            String name = pendingSaveName;
            pendingSaveBytes = null;
            pendingSaveName = null;
            if (granted && bytes != null && name != null) {
                boolean ok = saveImageLegacy(bytes, name);
                toastOnUi(ok ? "🖼️ 사진 앨범(Pictures/" + ALBUM_DIR + ")에 저장했어요." : "이미지를 저장하지 못했어요. 다시 시도해 주세요.");
            } else if (!granted) {
                Toast.makeText(this, "저장 권한을 허용해야 앨범에 저장할 수 있어요.", Toast.LENGTH_LONG).show();
            }
            return;
        }
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
    }

    private void refreshTutorAlarmUi() {
        if (webView == null) return;
        try {
            webView.evaluateJavascript(
                    "(function(){try{if(window.VnTutor&&window.VnTutor.refreshAlarmUI)window.VnTutor.refreshAlarmUI();}catch(e){}})();",
                    null);
        } catch (Exception ignored) {
        }
    }

    // ---------------------------------------------------------------- 이미지 앨범 저장 (2026-12-28 v1.1.2)

    /**
     * window.VnAndroid.saveImage(dataUrl, fileName) 및 DownloadListener 공용.
     * data:image/png;base64,... 를 디코드해 사진 앨범(Pictures/베트남가수만들기)에 PNG 로 저장한다.
     */
    void saveImageDataUrl(final String dataUrl, final String fileName) {
        if (dataUrl == null || dataUrl.isEmpty()) {
            toastOnUi("이미지를 저장하지 못했어요.");
            return;
        }
        try {
            String header = "";
            String payload = dataUrl;
            int comma = dataUrl.indexOf(',');
            if (dataUrl.startsWith("data:") && comma > 0) {
                header = dataUrl.substring(0, comma);
                payload = dataUrl.substring(comma + 1);
            }
            byte[] bytes;
            if (header.contains(";base64")) {
                bytes = android.util.Base64.decode(payload, android.util.Base64.DEFAULT);
            } else {
                bytes = Uri.decode(payload).getBytes("UTF-8");
            }
            if (bytes == null || bytes.length < 8) {
                toastOnUi("이미지를 저장하지 못했어요.");
                return;
            }
            final String name = safeImageName(fileName);

            if (Build.VERSION.SDK_INT >= 29) {
                boolean ok = saveImageToMediaStore(bytes, name);
                toastOnUi(ok ? "🖼️ 사진 앨범(Pictures/" + ALBUM_DIR + ")에 저장했어요." : "이미지를 저장하지 못했어요. 다시 시도해 주세요.");
                return;
            }
            // Android 9 이하: Pictures 폴더에 쓰려면 저장 권한이 필요하다
            if (checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED) {
                boolean ok = saveImageLegacy(bytes, name);
                toastOnUi(ok ? "🖼️ 사진 앨범(Pictures/" + ALBUM_DIR + ")에 저장했어요." : "이미지를 저장하지 못했어요. 다시 시도해 주세요.");
                return;
            }
            pendingSaveBytes = bytes;
            pendingSaveName = name;
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, REQ_WRITE_STORAGE);
                }
            });
        } catch (Exception e) {
            toastOnUi("이미지를 저장하지 못했어요.");
        }
    }

    /**
     * window.VnAndroid.shareImage(dataUrl, fileName) — 2026-12-29 v1.1.3.
     * base64 PNG 를 getCacheDir()/shared_images/ 에 저장하고 FileProvider(content://) URI 로
     * 안드로이드 공유 시트(카카오톡·다른 앱)를 연다.
     */
    boolean shareImageDataUrl(final String dataUrl, final String fileName) {
        if (dataUrl == null || dataUrl.isEmpty()) {
            toastOnUi("이미지를 공유하지 못했어요.");
            return false;
        }
        try {
            byte[] bytes = decodeImageDataUrl(dataUrl);
            if (bytes == null || bytes.length < 8) {
                toastOnUi("이미지를 공유하지 못했어요.");
                return false;
            }
            final String name = safeImageName(fileName);
            File dir = new File(getCacheDir(), "shared_images");
            if (!dir.exists() && !dir.mkdirs()) {
                toastOnUi("이미지를 공유하지 못했어요.");
                return false;
            }
            // 이전에 공유한 이미지는 지운다 (캐시가 쌓이지 않게)
            File[] olds = dir.listFiles();
            if (olds != null) {
                for (File f : olds) {
                    if (f.isFile() && !f.getName().equals(name)) {
                        try { f.delete(); } catch (Exception ignored) { }
                    }
                }
            }
            File out = new File(dir, name);
            FileOutputStream fos = new FileOutputStream(out);
            try {
                fos.write(bytes);
                fos.flush();
            } finally {
                try { fos.close(); } catch (Exception ignored) { }
            }
            final Uri uri = FileProvider.getUriForFile(this, getPackageName() + ".fileprovider", out);
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        Intent send = new Intent(Intent.ACTION_SEND);
                        send.setType("image/png");
                        send.putExtra(Intent.EXTRA_STREAM, uri);
                        send.setClipData(ClipData.newRawUri("image", uri));
                        send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                        Intent chooser = Intent.createChooser(send, "이미지 공유 (카카오톡·다른 앱)");
                        chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                        startActivity(chooser);
                    } catch (ActivityNotFoundException e) {
                        Toast.makeText(MainActivity.this, "공유할 수 있는 앱이 없어요.", Toast.LENGTH_LONG).show();
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "공유 창을 열지 못했어요.", Toast.LENGTH_LONG).show();
                    }
                }
            });
            return true;
        } catch (Exception e) {
            toastOnUi("이미지를 공유하지 못했어요.");
            return false;
        }
    }

    /** data:image/png;base64,... 문자열을 PNG 바이트로 디코드한다 */
    private static byte[] decodeImageDataUrl(String dataUrl) throws Exception {
        String header = "";
        String payload = dataUrl;
        int comma = dataUrl.indexOf(',');
        if (dataUrl.startsWith("data:") && comma > 0) {
            header = dataUrl.substring(0, comma);
            payload = dataUrl.substring(comma + 1);
        }
        if (header.contains(";base64")) {
            return android.util.Base64.decode(payload, android.util.Base64.DEFAULT);
        }
        return Uri.decode(payload).getBytes("UTF-8");
    }

    /** Android 10+: MediaStore.Images.Media 로 앨범에 저장 (권한 없이 가능) */
    private boolean saveImageToMediaStore(byte[] bytes, String name) {
        Uri uri = null;
        try {
            ContentValues values = new ContentValues();
            values.put(MediaStore.Images.Media.DISPLAY_NAME, name);
            values.put(MediaStore.Images.Media.MIME_TYPE, "image/png");
            values.put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/" + ALBUM_DIR);
            values.put(MediaStore.Images.Media.IS_PENDING, 1);
            uri = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values);
            if (uri == null) return false;
            OutputStream os = getContentResolver().openOutputStream(uri);
            if (os == null) {
                getContentResolver().delete(uri, null, null);
                return false;
            }
            try {
                os.write(bytes);
                os.flush();
            } finally {
                try { os.close(); } catch (Exception ignored) { }
            }
            ContentValues done = new ContentValues();
            done.put(MediaStore.Images.Media.IS_PENDING, 0);
            getContentResolver().update(uri, done, null, null);
            return true;
        } catch (Exception e) {
            try { if (uri != null) getContentResolver().delete(uri, null, null); } catch (Exception ignored) { }
            return false;
        }
    }

    /** Android 9 이하: Pictures/베트남가수만들기 폴더에 파일로 저장하고 갤러리 스캔 */
    private boolean saveImageLegacy(byte[] bytes, String name) {
        FileOutputStream fos = null;
        try {
            File dir = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES), ALBUM_DIR);
            if (!dir.exists() && !dir.mkdirs()) return false;
            File out = new File(dir, name);
            fos = new FileOutputStream(out);
            fos.write(bytes);
            fos.flush();
            try { fos.close(); } catch (Exception ignored) { }
            fos = null;
            MediaScannerConnection.scanFile(this, new String[]{out.getAbsolutePath()}, new String[]{"image/png"}, null);
            return true;
        } catch (Exception e) {
            try { if (fos != null) fos.close(); } catch (Exception ignored) { }
            return false;
        }
    }

    private static String safeImageName(String fileName) {
        String name = (fileName == null) ? "" : fileName.replaceAll("[\\\\/:*?\"<>|\r\n\t]+", "_").trim();
        if (name.isEmpty()) name = "vpop-summary-A4";
        if (!name.toLowerCase(Locale.ROOT).endsWith(".png")) name = name + ".png";
        if (name.length() > 80) name = name.substring(0, 76) + ".png";
        return name;
    }

    private void toastOnUi(final String msg) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (!isFinishing()) Toast.makeText(MainActivity.this, msg, Toast.LENGTH_LONG).show();
            }
        });
    }

    /** DownloadListener: data:/blob: URL 은 앨범에 저장, 나머지는 외부 앱/브라우저로 넘긴다 */
    private void handleDownload(String url, String contentDisposition) {
        if (url == null) return;
        if (url.startsWith("data:")) {
            saveImageDataUrl(url, fileNameFromDisposition(contentDisposition));
            return;
        }
        if (url.startsWith("blob:")) {
            fetchBlobAndSave(url, fileNameFromDisposition(contentDisposition));
            return;
        }
        openExternally(Uri.parse(url));
    }

    /**
     * blob: URL 은 페이지(WebView) 안에서만 읽을 수 있다 →
     * 페이지에서 fetch→FileReader 로 dataURL 을 만든 뒤 window.VnAndroid.saveImage 로 넘긴다.
     */
    private void fetchBlobAndSave(final String blobUrl, final String fileName) {
        if (webView == null) return;
        final String js = "(function(){try{fetch(" + JSONObject.quote(blobUrl) + ")"
                + ".then(function(r){return r.blob();})"
                + ".then(function(b){var fr=new FileReader();"
                + "fr.onload=function(){try{window.VnAndroid&&window.VnAndroid.saveImage(String(fr.result),"
                + JSONObject.quote(fileName) + ");}catch(e){}};"
                + "fr.readAsDataURL(b);})"
                + ".catch(function(){});}catch(e){}})();";
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                try { webView.evaluateJavascript(js, null); } catch (Exception ignored) { }
            }
        });
    }

    private static String fileNameFromDisposition(String cd) {
        String name = null;
        if (cd != null && !cd.isEmpty()) {
            try {
                java.util.regex.Matcher m = java.util.regex.Pattern
                        .compile("filename\\*=([^']*)''([^;]+)").matcher(cd);
                if (m.find()) name = Uri.decode(m.group(2)).trim();
                if (name == null || name.isEmpty()) {
                    m = java.util.regex.Pattern.compile("filename=\"?([^\";]+)\"?").matcher(cd);
                    if (m.find()) name = m.group(1).trim();
                }
            } catch (Exception ignored) { }
        }
        return (name == null || name.isEmpty()) ? "vpop-summary-A4.png" : name;
    }

    // ---------------------------------------------------------------- 뒤로가기 / 생명주기

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        if (webView != null) {
            webView.saveState(outState);
        }
    }

    @Override
    protected void onPause() {
        if (webView != null) {
            webView.onPause();
            webView.pauseTimers();
        }
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            webView.resumeTimers();
            webView.onResume();
        }
        refreshTutorAlarmUi();
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.loadUrl("about:blank");
            webView.stopLoading();
            webView.setWebChromeClient(null);
            webView.setWebViewClient(null);
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}
