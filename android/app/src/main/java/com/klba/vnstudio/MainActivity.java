package com.klba.vnstudio;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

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

    /** 📞 전화 과외 알람에서 앱을 열 때 쓰는 액션·엑스트라·주소 (2026-12-27 v1.1.0) */
    static final String ACTION_TUTOR_CALL = "com.klba.vnstudio.action.OPEN_TUTOR_CALL";
    static final String EXTRA_TUTOR_CALL = "tutor_call";
    private static final String CALL_URL = HOME_URL + "?call=linh";

    private WebView webView;
    /** 마이크 권한을 기다리는 중인 웹 요청 (권한 허용 후 이어서 승인한다) */
    private PermissionRequest pendingAudioRequest;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#F6F3ED"));
        configureWebView(webView);
        // 📞 린 선생님 전화 과외 알람 브리지 (window.VnAlarmBridge)
        webView.addJavascriptInterface(new TutorAlarmBridge(this), "VnAlarmBridge");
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

        s.setUserAgentString(s.getUserAgentString() + " VNStudioApp/1.1");

        view.setWebViewClient(new VnWebViewClient());
        view.setWebChromeClient(new VnChromeClient());
        view.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimeType, long contentLength) {
                openExternally(Uri.parse(url));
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
