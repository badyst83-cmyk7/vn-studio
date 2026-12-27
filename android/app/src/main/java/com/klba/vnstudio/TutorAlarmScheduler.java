package com.klba.vnstudio;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;

/**
 * 📞 린 선생님 1:1 전화 과외 알람 예약.
 *
 * 웹앱(VnTutor)이 window.VnAlarmBridge.setTutorAlarmSchedule(json) 로 넘긴
 * { days:[0(일)~6(토)], time:"HH:MM", enabled:true, url:"...?call=linh" } 를
 * SharedPreferences 에 저장하고, AlarmManager 로 "다음 약속 시각" 한 번을 예약한다.
 * 알람이 울리면 TutorAlarmReceiver 가 다음 회차를 다시 예약한다.
 * Android 12+ 에서 정확한 알람이 막혀 있으면 setAndAllowWhileIdle 로 안전하게 대체한다.
 */
final class TutorAlarmScheduler {

    static final String PREFS = "vn_tutor_alarm";
    static final String KEY_DAYS = "days";
    static final String KEY_TIME = "time";
    static final String KEY_ENABLED = "enabled";
    static final String KEY_URL = "url";
    static final int REQ_CODE = 7701;
    static final int REQ_TEST = 7702;
    static final String ACTION_TUTOR_ALARM = "com.klba.vnstudio.action.TUTOR_ALARM";
    static final String ACTION_TUTOR_TEST = "com.klba.vnstudio.action.TUTOR_ALARM_TEST";
    static final String CALL_URL_DEFAULT = "https://badyst83-cmyk7.github.io/vn-studio/?call=linh";

    private TutorAlarmScheduler() {
    }

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /** 웹에서 넘어온 스케줄을 저장하고 다음 알람을 예약한다. */
    static void saveAndSchedule(Context ctx, String json) {
        try {
            JSONObject o = new JSONObject(json == null || json.length() == 0 ? "{}" : json);
            List<Integer> days = new ArrayList<>();
            JSONArray arr = o.optJSONArray("days");
            if (arr != null) {
                for (int i = 0; i < arr.length(); i++) {
                    int d = arr.optInt(i, -1);
                    if (d >= 0 && d <= 6 && !days.contains(d)) days.add(d);
                }
            }
            String time = o.optString("time", "21:00");
            boolean enabled = o.optBoolean("enabled", true);
            String url = o.optString("url", CALL_URL_DEFAULT);
            if (url == null || !url.startsWith("https://")) url = CALL_URL_DEFAULT;
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < days.size(); i++) {
                if (i > 0) sb.append(',');
                sb.append(days.get(i));
            }
            prefs(ctx).edit()
                    .putString(KEY_DAYS, sb.toString())
                    .putString(KEY_TIME, time)
                    .putBoolean(KEY_ENABLED, enabled)
                    .putString(KEY_URL, url)
                    .apply();
            cancel(ctx);
            if (enabled && !days.isEmpty()) scheduleNext(ctx);
        } catch (Exception ignored) {
        }
    }

    /** 예약된 알람(정기·테스트)을 모두 취소한다. 저장된 스케줄은 남긴다. */
    static void cancel(Context ctx) {
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        try {
            am.cancel(alarmPending(ctx, ACTION_TUTOR_ALARM, REQ_CODE, null));
            am.cancel(alarmPending(ctx, ACTION_TUTOR_TEST, REQ_TEST, null));
        } catch (Exception ignored) {
        }
        PendingIntent old = existingPending(ctx, ACTION_TUTOR_ALARM, REQ_CODE);
        if (old != null) {
            try { am.cancel(old); } catch (Exception ignored) {}
        }
    }

    private static PendingIntent alarmPending(Context ctx, String action, int req, String url) {
        Intent i = new Intent(ctx, TutorAlarmReceiver.class);
        i.setAction(action);
        if (url != null) i.putExtra("url", url);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) flags |= PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getBroadcast(ctx, req, i, flags);
    }

    private static PendingIntent existingPending(Context ctx, String action, int req) {
        Intent i = new Intent(ctx, TutorAlarmReceiver.class);
        i.setAction(action);
        int flags = PendingIntent.FLAG_NO_CREATE;
        if (Build.VERSION.SDK_INT >= 23) flags |= PendingIntent.FLAG_IMMUTABLE;
        try {
            return PendingIntent.getBroadcast(ctx, req, i, flags);
        } catch (Exception e) {
            return null;
        }
    }

    /** 저장된 스케줄에서 "다음 약속 시각"을 찾아 한 번 예약한다. */
    static void scheduleNext(Context ctx) {
        SharedPreferences p = prefs(ctx);
        if (!p.getBoolean(KEY_ENABLED, false)) return;
        List<Integer> days = parseDays(p.getString(KEY_DAYS, ""));
        if (days.isEmpty()) return;
        String time = p.getString(KEY_TIME, "21:00");
        String url = p.getString(KEY_URL, CALL_URL_DEFAULT);
        long at = nextTrigger(days, time, System.currentTimeMillis());
        if (at <= 0) return;
        setAlarm(ctx, at, alarmPending(ctx, ACTION_TUTOR_ALARM, REQ_CODE, url));
    }

    /** days(0=일~6=토) 중 지금(now) 이후 가장 가까운 time(HH:MM) 시각(ms). 없으면 -1. */
    static long nextTrigger(List<Integer> days, String time, long now) {
        if (days == null || days.isEmpty()) return -1;
        int hh = 21, mm = 0;
        try {
            String[] parts = (time == null ? "21:00" : time).split(":");
            hh = Math.max(0, Math.min(23, Integer.parseInt(parts[0].trim())));
            mm = Math.max(0, Math.min(59, Integer.parseInt(parts[1].trim())));
        } catch (Exception ignored) {
        }
        Calendar base = Calendar.getInstance();
        base.setTimeInMillis(now);
        for (int i = 0; i < 9; i++) {
            Calendar c = (Calendar) base.clone();
            c.add(Calendar.DAY_OF_YEAR, i);
            c.set(Calendar.HOUR_OF_DAY, hh);
            c.set(Calendar.MINUTE, mm);
            c.set(Calendar.SECOND, 0);
            c.set(Calendar.MILLISECOND, 0);
            int dow = c.get(Calendar.DAY_OF_WEEK) - 1;   // Calendar.SUNDAY(1) → 0
            if (!days.contains(dow)) continue;
            if (c.getTimeInMillis() > now + 1000) return c.getTimeInMillis();
        }
        return -1;
    }

    static void setAlarm(Context ctx, long at, PendingIntent pi) {
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        if (am == null) return;
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                if (am.canScheduleExactAlarms()) {
                    am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
                } else {
                    am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
                }
            } else if (Build.VERSION.SDK_INT >= 23) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            } else {
                am.setExact(AlarmManager.RTC_WAKEUP, at, pi);
            }
        } catch (SecurityException e) {
            try {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            } catch (Exception ignored) {
            }
        } catch (Exception ignored) {
        }
    }

    /** 몇 초 뒤 테스트 전화(알람) — 정기 스케줄과 별개로 한 번 울린다. */
    static void scheduleTest(Context ctx, int seconds) {
        int sec = Math.max(1, Math.min(120, seconds));
        long at = System.currentTimeMillis() + sec * 1000L;
        String url = prefs(ctx).getString(KEY_URL, CALL_URL_DEFAULT);
        setAlarm(ctx, at, alarmPending(ctx, ACTION_TUTOR_TEST, REQ_TEST, url));
    }

    static List<Integer> parseDays(String s) {
        List<Integer> out = new ArrayList<>();
        if (s == null || s.length() == 0) return out;
        String[] parts = s.split(",");
        for (String p : parts) {
            try {
                int d = Integer.parseInt(p.trim());
                if (d >= 0 && d <= 6 && !out.contains(d)) out.add(d);
            } catch (Exception ignored) {
            }
        }
        return out;
    }

    /** 웹 화면에 알려 줄 현재 상태(권한·다음 알람 시각). */
    static JSONObject status(Context ctx) {
        JSONObject o = new JSONObject();
        try {
            AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
            boolean exact = true;
            if (Build.VERSION.SDK_INT >= 31) {
                exact = am != null && am.canScheduleExactAlarms();
            }
            boolean notif = true;
            if (Build.VERSION.SDK_INT >= 33) {
                notif = ctx.checkSelfPermission("android.permission.POST_NOTIFICATIONS") == PackageManager.PERMISSION_GRANTED;
            }
            SharedPreferences p = prefs(ctx);
            boolean enabled = p.getBoolean(KEY_ENABLED, false);
            long next = 0;
            if (enabled) {
                next = nextTrigger(parseDays(p.getString(KEY_DAYS, "")), p.getString(KEY_TIME, "21:00"), System.currentTimeMillis());
            }
            o.put("exact", exact);
            o.put("notifications", notif);
            o.put("enabled", enabled);
            o.put("next", next);
            o.put("version", 110);
        } catch (Exception ignored) {
        }
        return o;
    }
}
