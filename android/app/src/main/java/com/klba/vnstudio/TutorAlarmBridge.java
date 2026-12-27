package com.klba.vnstudio;

import android.webkit.JavascriptInterface;

/**
 * 웹앱에 노출하는 안드로이드 알람 브리지 (window.VnAlarmBridge).
 *
 *  · setTutorAlarmSchedule(json) — { days:[0~6], time:"HH:MM", enabled:true, url:"...?call=linh" }
 *  · cancelTutorAlarms()
 *  · scheduleTestAlarm(seconds)
 *  · getTutorAlarmStatus() → JSON 문자열 { exact, notifications, enabled, next, version }
 */
public class TutorAlarmBridge {

    private final MainActivity activity;

    TutorAlarmBridge(MainActivity activity) {
        this.activity = activity;
    }

    @JavascriptInterface
    public void setTutorAlarmSchedule(final String json) {
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                activity.ensureTutorAlarmPermissions();
                TutorAlarmScheduler.saveAndSchedule(activity.getApplicationContext(), json);
            }
        });
    }

    @JavascriptInterface
    public void cancelTutorAlarms() {
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                TutorAlarmScheduler.cancel(activity.getApplicationContext());
            }
        });
    }

    @JavascriptInterface
    public void scheduleTestAlarm(final int seconds) {
        activity.runOnUiThread(new Runnable() {
            @Override
            public void run() {
                activity.ensureTutorAlarmPermissions();
                TutorAlarmScheduler.scheduleTest(activity.getApplicationContext(), seconds);
            }
        });
    }

    @JavascriptInterface
    public String getTutorAlarmStatus() {
        return TutorAlarmScheduler.status(activity.getApplicationContext()).toString();
    }
}
