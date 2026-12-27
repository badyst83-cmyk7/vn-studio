package com.klba.vnstudio;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

/**
 * 📞 린 선생님 1:1 전화 과외 알람 수신기.
 * 알람이 울리면 고우선순위 알림 채널 + FullScreenIntent 로 전화 수신 화면을 띄우고,
 * 정기 알람이면 다음 회차를 다시 예약한다.
 */
public class TutorAlarmReceiver extends BroadcastReceiver {

    static final String CHANNEL_ID = "vn_tutor_call";
    static final int NOTI_ID_ALARM = 7710;
    static final int NOTI_ID_TEST = 7711;

    @Override
    public void onReceive(Context context, Intent intent) {
        if (context == null || intent == null) return;
        String action = intent.getAction();
        boolean test = TutorAlarmScheduler.ACTION_TUTOR_TEST.equals(action);
        String url = intent.getStringExtra("url");
        if (url == null || !url.startsWith("https://")) url = TutorAlarmScheduler.CALL_URL_DEFAULT;

        if (!test) {
            try { TutorAlarmScheduler.scheduleNext(context); } catch (Exception ignored) {}
        }
        try { showCallNotification(context, test, url); } catch (Exception ignored) {}
    }

    static void showCallNotification(Context ctx, boolean test, String url) {
        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID, "린 선생님 전화 과외", NotificationManager.IMPORTANCE_HIGH);
            ch.setDescription("정해 둔 시간에 린 선생님 1:1 전화 과외 알람이 울려요");
            ch.enableVibration(true);
            ch.setVibrationPattern(new long[]{0, 500, 250, 500, 250, 800});
            ch.enableLights(true);
            ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
            try {
                AudioAttributes attrs = new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build();
                Uri ring = Settings.System.DEFAULT_RINGTONE_URI;
                if (ring == null) ring = Settings.System.DEFAULT_NOTIFICATION_URI;
                ch.setSound(ring, attrs);
            } catch (Exception ignored) {}
            nm.createNotificationChannel(ch);
        }

        Intent open = new Intent(ctx, MainActivity.class);
        open.setAction(MainActivity.ACTION_TUTOR_CALL);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        open.putExtra(MainActivity.EXTRA_TUTOR_CALL, true);
        open.setData(Uri.parse(url));
        int pflags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) pflags |= PendingIntent.FLAG_IMMUTABLE;
        int req = test ? NOTI_ID_TEST : NOTI_ID_ALARM;
        PendingIntent pi = PendingIntent.getActivity(ctx, req, open, pflags);

        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            b = new Notification.Builder(ctx, CHANNEL_ID);
        } else {
            b = new Notification.Builder(ctx);
        }
        b.setSmallIcon(R.drawable.ic_stat_call)
                .setContentTitle(test ? "📞 린 선생님 테스트 전화" : "📞 린 선생님 1:1 전화 과외")
                .setContentText("눌러서 받으면 오늘의 베트남어를 바로 시작해요!")
                .setContentIntent(pi)
                .setAutoCancel(true)
                .setCategory(Notification.CATEGORY_CALL)
                .setPriority(Notification.PRIORITY_MAX)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setFullScreenIntent(pi, true)
                .setVibrate(new long[]{0, 500, 250, 500, 250, 800});
        if (Build.VERSION.SDK_INT < 26) {
            try { b.setSound(Settings.System.DEFAULT_NOTIFICATION_URI); } catch (Exception ignored) {}
        }
        Notification n = b.build();
        try {
            nm.notify(req, n);
        } catch (SecurityException ignored) {
            // 알림 권한이 없으면 조용히 넘어간다(앱 안에서 다시 허용을 요청한다)
        }
    }

    static void cancelNotification(Context ctx) {
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) {
                nm.cancel(NOTI_ID_ALARM);
                nm.cancel(NOTI_ID_TEST);
            }
        } catch (Exception ignored) {
        }
    }
}
