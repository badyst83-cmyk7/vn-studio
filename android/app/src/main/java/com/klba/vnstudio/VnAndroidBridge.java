package com.klba.vnstudio;

import android.webkit.JavascriptInterface;

/**
 * 웹앱에 노출하는 안드로이드 저장 브리지 (window.VnAndroid) — 2026-12-28 v1.1.2.
 *
 *  · saveImage(dataUrl, fileName) — data:image/png;base64,... 를 사진 앨범
 *    (Pictures/베트남가수만들기)에 PNG 파일로 저장한다.
 *  · shareImage(dataUrl, fileName) — 같은 PNG 를 캐시 폴더에 저장한 뒤 FileProvider 로
 *    content:// URI 를 만들어 안드로이드 공유 시트(카카오톡·다른 앱)를 연다 (v1.1.3, 2026-12-29).
 *
 * 웹의 &lt;a download href="blob:..."&gt; 는 WebView DownloadListener 가 blob 을 읽어
 * dataURL 로 바꾼 뒤 이 메서드로 넘긴다(MainActivity.fetchBlobAndSave).
 */
public class VnAndroidBridge {

    private final MainActivity activity;

    VnAndroidBridge(MainActivity activity) {
        this.activity = activity;
    }

    @JavascriptInterface
    public void saveImage(String dataUrl, String fileName) {
        activity.saveImageDataUrl(dataUrl, fileName);
    }

    @JavascriptInterface
    public boolean shareImage(String dataUrl, String fileName) {
        return activity.shareImageDataUrl(dataUrl, fileName);
    }
}
