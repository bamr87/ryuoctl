// SPDX-License-Identifier: GPL-3.0-or-later
//
// ryuoctl live dashboard -- runs ON the ASUS ROG Ryuo IV cooler (Android 13).
//
// Started by ryuoctl over adb, nothing installed:
//   adb push ryuoctl-dash.jar /data/local/tmp/
//   adb shell CLASSPATH=/data/local/tmp/ryuoctl-dash.jar app_process / RyuoDash
//   adb forward tcp:<port> localabstract:ryuoctl-dash
// then the PC writes one JSON telemetry object per line to that port.
//
// It draws its own full-panel layer above the stock HomeUI, shown only while
// fresh telemetry is arriving; when the PC goes quiet or disconnects the
// layer hides and the ASUS screen is visible again. The process ends with the
// adb shell that started it, and a cooler reboot removes every trace.
//
// The approach (an app_process SurfaceControl layer on layer stack 0) follows
// shorti1996/ryuo-display's stream receiver; the drawing is ryuoctl's own.

import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.view.Surface;
import android.view.SurfaceControl;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

public class RyuoDash {
    static final String VERSION = "2";
    static final int W = 2240, H = 1080;
    static final int SPLIT = 1606;             // the bend: main face | side strip
    static final int HISTORY = 120;            // samples kept for graphs (1 Hz)
    static final long STALE_MS = 6000;         // hide the layer after this much silence

    // ------------------------------------------------------------------ state
    static final class Hist {
        final float[] v = new float[HISTORY];
        int n;
        void push(float x) {
            System.arraycopy(v, 1, v, 0, HISTORY - 1);
            v[HISTORY - 1] = x;
            if (n < HISTORY) n++;
        }
        float max(float floor) {
            float m = floor;
            for (int i = HISTORY - n; i < HISTORY; i++) m = Math.max(m, v[i]);
            return m;
        }
    }

    static final class State {
        volatile long lastData;               // uptime ms of the last telemetry line
        volatile long sampleAt;               // uptime ms the current sample arrived
        volatile boolean connected;
        long hostClockOffset;                 // host epoch ms - local uptime ms
        String tz = "UTC";
        boolean fahrenheit;
        int accent = 0xFFE5252B;
        String cpuName = "CPU", gpuName = "GPU", host = "";
        long uptimeS;
        // targets
        float cpuUse, cpuTemp, cpuMhz, cpuW, gpuUse, gpuTemp, gpuMhz, gpuW, gpuCap, gpuFan;
        float vramUsed, vramTotal, memUsed, memTotal, memTemp, diskUsed, diskTotal, diskTemp;
        float boardTemp, up, down;
        float[] cores = new float[0];
        String[] fanNames = new String[0];
        float[] fanVals = new float[0];
        final Hist hCpuUse = new Hist(), hCpuTemp = new Hist(), hGpuUse = new Hist(),
                hGpuTemp = new Hist(), hUp = new Hist(), hDown = new Hist();

        synchronized void update(JSONObject j, long now) {
            JSONObject c = j.optJSONObject("cpu"), g = j.optJSONObject("gpu"),
                    m = j.optJSONObject("memory"), d = j.optJSONObject("disk"),
                    n = j.optJSONObject("network"), b = j.optJSONObject("motherboard"),
                    x = j.optJSONObject("dash");
            if (x != null) {
                cpuName = x.optString("cpuName", cpuName);
                gpuName = x.optString("gpuName", gpuName);
                tz = x.optString("tz", tz);
                host = x.optString("host", host);
                uptimeS = x.optLong("uptime", 0);
                fahrenheit = x.optBoolean("fahrenheit", false);
                try { accent = Color.parseColor(x.optString("accent", "#E5252B")); }
                catch (IllegalArgumentException ignored) { }
                vramUsed = (float) x.optDouble("vramUsed", 0);
                vramTotal = (float) x.optDouble("vramTotal", 0);
                gpuCap = (float) x.optDouble("gpuPowerCap", 0);
                JSONArray cs = x.optJSONArray("cores");
                if (cs != null) {
                    float[] nc = new float[cs.length()];
                    for (int i = 0; i < nc.length; i++) nc[i] = (float) cs.optDouble(i, 0);
                    cores = nc;
                }
            }
            if (c != null) {
                cpuUse = (float) c.optDouble("usage", 0);
                cpuTemp = (float) c.optDouble("temperature", 0);
                cpuMhz = (float) c.optDouble("speedAverage", 0);
                cpuW = (float) c.optDouble("power", 0);
            }
            if (g != null) {
                gpuUse = (float) g.optDouble("load", 0);
                gpuTemp = (float) g.optDouble("temperature", 0);
                gpuMhz = (float) g.optDouble("speed", 0);
                gpuW = (float) g.optDouble("power", 0);
                gpuFan = (float) g.optDouble("fan", 0);
            }
            if (m != null) {
                memUsed = (float) m.optDouble("used", 0);
                memTotal = (float) m.optDouble("total", 0);
                memTemp = (float) m.optDouble("temperature", 0);
            }
            if (d != null) {
                diskUsed = (float) d.optDouble("used", 0);
                diskTotal = (float) d.optDouble("total", 0);
                diskTemp = (float) d.optDouble("temperature", 0);
            }
            if (n != null) {
                up = (float) n.optDouble("upload", 0);
                down = (float) n.optDouble("download", 0);
            }
            if (b != null) boardTemp = (float) b.optDouble("temperature", 0);
            JSONArray fans = j.optJSONArray("fans");
            if (fans != null) {
                int k = Math.min(fans.length(), 6);
                fanNames = new String[k];
                fanVals = new float[k];
                for (int i = 0; i < k; i++) {
                    JSONObject f = fans.optJSONObject(i);
                    fanNames[i] = f == null ? "" : f.optString("name", "");
                    fanVals[i] = f == null ? 0 : (float) f.optDouble("value", 0);
                }
            }
            long ts = j.optLong("timestamp", 0);
            if (ts > 0) hostClockOffset = ts - now;
            hCpuUse.push(cpuUse); hCpuTemp.push(cpuTemp);
            hGpuUse.push(gpuUse); hGpuTemp.push(gpuTemp);
            hUp.push(up); hDown.push(down);
            sampleAt = now;
            lastData = now;
        }
    }

    // Values on screen glide toward their targets instead of jumping.
    static final class Smooth {
        float v;
        boolean init;
        float step(float target, float dt) {
            if (!init || Float.isNaN(v)) { v = target; init = true; }
            v += (target - v) * (1f - (float) Math.exp(-dt * 5f));
            return v;
        }
    }

    static long uptime() { return android.os.SystemClock.uptimeMillis(); }

    static void log(String s) { System.out.println("ryuoctl-dash: " + s); System.out.flush(); }

    // ------------------------------------------------------------------ main
    public static void main(String[] args) {
        try {
            run(args);
        } catch (Throwable t) {
            log("fatal: " + t);
            t.printStackTrace(System.out);
            System.out.flush();
            System.exit(1);
        }
    }

    static void run(String[] args) throws Exception {
        // Zygote preloads the system fonts and sets the native default typeface;
        // app_process skips that, and hwui asserts the first time text is drawn.
        try {
            Method load = Typeface.class.getDeclaredMethod("loadPreinstalledSystemFontMap");
            load.setAccessible(true);
            load.invoke(null);
        } catch (Throwable t) {
            log("font preload failed: " + t);
        }
        String socketName = args.length > 0 ? args[0] : "ryuoctl-dash";
        int fps = args.length > 1 ? Integer.parseInt(args[1]) : 20;

        SurfaceControl sc = new SurfaceControl.Builder()
                .setName("ryuoctl-dash")
                .setBufferSize(W, H)
                .setFormat(PixelFormat.RGBX_8888)
                .setOpaque(true)
                .build();
        SurfaceControl.Transaction tx = new SurfaceControl.Transaction();
        // Hidden API: a parentless layer is on no display until given a layer stack.
        Method setLayerStack = SurfaceControl.Transaction.class
                .getMethod("setLayerStack", SurfaceControl.class, int.class);
        setLayerStack.invoke(tx, sc, 0);
        tx.setLayer(sc, Integer.MAX_VALUE - 1).setVisibility(sc, false).apply();
        Surface surface = new Surface(sc);

        final State st = new State();
        final LocalServerSocket server = new LocalServerSocket(socketName);
        Thread net = new Thread(() -> serve(server, st), "net");
        net.setDaemon(true);
        net.start();
        log("v" + VERSION + " listening on localabstract:" + socketName + " at " + fps + " fps");

        Renderer r = new Renderer(st);
        boolean hw = true, shown = false;
        long frameMs = 1000 / Math.max(1, fps), lastFrame = uptime(), statAt = uptime();
        int frames = 0;
        while (true) {
            long now = uptime();
            boolean active = st.connected && now - st.lastData < STALE_MS;
            if (!active) {
                if (shown) {
                    new SurfaceControl.Transaction().setVisibility(sc, false).apply();
                    shown = false;
                    log("hidden (no telemetry)");
                }
                Thread.sleep(200);
                lastFrame = uptime();
                continue;
            }
            Canvas c;
            try {
                c = hw ? surface.lockHardwareCanvas() : surface.lockCanvas(null);
            } catch (Throwable t) {
                if (!hw) throw t;
                log("hardware canvas unavailable (" + t + "), using software");
                hw = false;
                continue;
            }
            try {
                r.draw(c, (now - lastFrame) / 1000f, now);
            } catch (RuntimeException e) {
                log("draw error: " + e);
                e.printStackTrace(System.out);
            } finally {
                surface.unlockCanvasAndPost(c);
            }
            lastFrame = now;
            if (!shown) {
                new SurfaceControl.Transaction().setVisibility(sc, true).apply();
                shown = true;
                log("shown (" + (hw ? "hardware" : "software") + " canvas)");
            }
            frames++;
            if (now - statAt >= 60000) {
                log(String.format(Locale.US, "%.1f fps", frames * 1000f / (now - statAt)));
                frames = 0;
                statAt = now;
            }
            long sleep = frameMs - (uptime() - now);
            if (sleep > 0) Thread.sleep(sleep);
        }
    }

    static void serve(LocalServerSocket server, State st) {
        while (true) {
            try (LocalSocket s = server.accept()) {
                log("PC connected");
                st.connected = true;
                BufferedReader in = new BufferedReader(
                        new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
                String line;
                while ((line = in.readLine()) != null) {
                    line = line.trim();
                    if (line.isEmpty()) continue;
                    try {
                        JSONObject j = new JSONObject(line);
                        if ("hide".equals(j.optString("cmd"))) { st.lastData = 0; continue; }
                        if ("quit".equals(j.optString("cmd"))) { log("quit"); System.exit(0); }
                        st.update(j, uptime());
                    } catch (Exception e) {
                        log("bad line: " + e);
                    }
                }
            } catch (Exception e) {
                log("connection error: " + e);
            } finally {
                st.connected = false;
                log("PC disconnected");
            }
        }
    }

    // ------------------------------------------------------------------ drawing
    static final class Renderer {
        final State st;
        final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG), stroke = new Paint(Paint.ANTI_ALIAS_FLAG),
                text = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.SUBPIXEL_TEXT_FLAG);
        // Under bare app_process the system font map is never loaded (no zygote), so
        // Typeface.create("sans-serif") returns null. Build faces from the variable
        // Roboto file directly; its wght/wdth axes give bold, condensed and light.
        final Typeface bold = font("'wght' 700, 'wdth' 85"),
                regular = font("'wght' 400, 'wdth' 85"),
                light = font("'wght' 250, 'wdth' 100");
        final Smooth sCpuUse = new Smooth(), sCpuTemp = new Smooth(), sGpuUse = new Smooth(),
                sGpuTemp = new Smooth(), sMem = new Smooth(), sDisk = new Smooth(),
                sVram = new Smooth(), sGpuW = new Smooth();
        Smooth[] sCores = new Smooth[0];
        final RectF rect = new RectF();
        final Path path = new Path();
        final SimpleDateFormat hm = new SimpleDateFormat("HH:mm", Locale.US),
                sec = new SimpleDateFormat("ss", Locale.US),
                day = new SimpleDateFormat("EEE d MMM", Locale.US);
        String tzApplied = "";
        long t0 = uptime();

        static final int BG = 0xFF000000, CARD = 0xFF0B0D12, GRID = 0xFF1A1E27, DIM = 0xFF6B7280,
                MID = 0xFFA7ADB8, BRIGHT = 0xFFE8EAEE, TRACK = 0xFF1C2029;

        static Typeface font(String axes) {
            for (String f : new String[]{"/system/fonts/Roboto-Regular.ttf",
                    "/system/fonts/RobotoStatic-Regular.ttf", "/system/fonts/DroidSans.ttf"}) {
                java.io.File file = new java.io.File(f);
                if (!file.exists()) continue;
                try {
                    Typeface t = new Typeface.Builder(file).setFontVariationSettings(axes).build();
                    if (t != null) return t;
                } catch (Throwable ignored) { }
                try {
                    return Typeface.createFromFile(file);
                } catch (Throwable ignored) { }
            }
            return Typeface.DEFAULT;
        }

        Renderer(State st) {
            this.st = st;
            stroke.setStyle(Paint.Style.STROKE);
            stroke.setStrokeCap(Paint.Cap.ROUND);
        }

        // Temperature -> colour: blue, green, yellow, orange, red.
        static int thermal(float t) {
            float[][] stops = {{30, 0x2E, 0x6B, 0xFF}, {50, 0x22, 0xC5, 0x5E},
                    {68, 0xEA, 0xB3, 0x08}, {80, 0xF9, 0x73, 0x16}, {92, 0xEF, 0x44, 0x44}};
            if (t <= stops[0][0]) return Color.rgb((int) stops[0][1], (int) stops[0][2], (int) stops[0][3]);
            for (int i = 1; i < stops.length; i++) {
                if (t <= stops[i][0]) {
                    float f = (t - stops[i - 1][0]) / (stops[i][0] - stops[i - 1][0]);
                    return Color.rgb((int) lerp(stops[i - 1][1], stops[i][1], f),
                            (int) lerp(stops[i - 1][2], stops[i][2], f),
                            (int) lerp(stops[i - 1][3], stops[i][3], f));
                }
            }
            float[] s = stops[stops.length - 1];
            return Color.rgb((int) s[1], (int) s[2], (int) s[3]);
        }

        static float lerp(float a, float b, float f) { return a + (b - a) * f; }

        static int alpha(int color, int a) { return (color & 0x00FFFFFF) | (a << 24); }

        String temp(float c) {
            return Math.round(st.fahrenheit ? c * 9 / 5 + 32 : c) + "°";
        }

        static String rate(float kbs) {
            if (kbs >= 1024 * 1024) return String.format(Locale.US, "%.1f GB/s", kbs / 1048576f);
            if (kbs >= 1024) return String.format(Locale.US, "%.1f MB/s", kbs / 1024f);
            return Math.round(kbs) + " KB/s";
        }

        void txt(Canvas c, String s, float x, float y, float size, int color, Typeface tf,
                 Paint.Align align) {
            text.setTypeface(tf);
            text.setTextSize(size);
            text.setColor(color);
            text.setTextAlign(align);
            c.drawText(s, x, y, text);
        }

        void draw(Canvas c, float dt, long now) {
            dt = Math.max(0.001f, Math.min(dt, 0.5f));
            State s = st;
            float cpuUse, cpuTemp, gpuUse, gpuTemp, mem, disk, vram, gpuW;
            float[] cores;
            synchronized (s) {
                cpuUse = sCpuUse.step(s.cpuUse, dt);
                cpuTemp = sCpuTemp.step(s.cpuTemp, dt);
                gpuUse = sGpuUse.step(s.gpuUse, dt);
                gpuTemp = sGpuTemp.step(s.gpuTemp, dt);
                mem = sMem.step(s.memTotal > 0 ? s.memUsed / s.memTotal : 0, dt);
                disk = sDisk.step(s.diskTotal > 0 ? s.diskUsed / s.diskTotal : 0, dt);
                vram = sVram.step(s.vramTotal > 0 ? s.vramUsed / s.vramTotal : 0, dt);
                gpuW = sGpuW.step(s.gpuW, dt);
                if (sCores.length != s.cores.length) {
                    sCores = new Smooth[s.cores.length];
                    for (int i = 0; i < sCores.length; i++) sCores[i] = new Smooth();
                }
                cores = new float[s.cores.length];
                for (int i = 0; i < cores.length; i++) cores[i] = sCores[i].step(s.cores[i], dt);
            }
            // fraction of the way to the next 1 Hz sample, for smooth graph scrolling
            float scroll = Math.min(1f, (now - s.sampleAt) / 1000f);

            c.drawColor(BG);
            // Burn-in protection: the whole layout orbits up to 10 px over ~8 minutes.
            float t = (now - t0) / 1000f;
            float ox = (float) (Math.sin(t * 2 * Math.PI / 480) * 10);
            float oy = (float) (Math.sin(t * 2 * Math.PI / 300 + 1.3) * 8);
            c.save();
            c.translate(ox, oy);

            drawCard(c, 40, 46, "CPU", s.cpuName, cpuUse, cpuTemp,
                    String.format(Locale.US, "%.2f GHz", s.cpuMhz / 1000f)
                            + (s.cpuW > 0 ? String.format(Locale.US, "   %d W", Math.round(s.cpuW)) : ""),
                    s.hCpuUse, s.hCpuTemp, scroll);
            drawCores(c, 520, 410, 1560, 486, cores);

            String gpuStats = String.format(Locale.US, "%d MHz   %d W", Math.round(s.gpuMhz), Math.round(gpuW))
                    + (s.gpuFan > 0 ? "   fan " + Math.round(s.gpuFan) + " rpm" : "   fan stopped");
            drawCard(c, 40, 566, "GPU", s.gpuName, gpuUse, gpuTemp, gpuStats, s.hGpuUse, s.hGpuTemp, scroll);
            float cap = s.gpuCap > 0 ? s.gpuCap : 0;
            drawBar(c, 520, 952, 1020, "VRAM", vram, s.vramTotal > 0
                    ? String.format(Locale.US, "%.1f / %.0f GB", s.vramUsed / 1024f, s.vramTotal / 1024f) : "-",
                    s.accent);
            drawBar(c, 1060, 952, 1560, "POWER", cap > 0 ? gpuW / cap : 0,
                    cap > 0 ? Math.round(gpuW) + " / " + Math.round(cap) + " W" : Math.round(gpuW) + " W",
                    thermal(40 + 55 * (cap > 0 ? gpuW / cap : 0)));

            drawStrip(c, now, mem, disk, scroll);
            c.restore();
        }

        void drawCard(Canvas c, float x, float y, String label, String name, float use, float temp,
                      String stats, Hist hUse, Hist hTemp, float scroll) {
            fill.setColor(CARD);
            rect.set(x, y, x + 1526, y + 468);
            c.drawRoundRect(rect, 28, 28, fill);

            // ring gauge: 270 degree track, usage arc in the temperature colour
            float cx = x + 230, cy = y + 238, r = 172;
            rect.set(cx - r, cy - r, cx + r, cy + r);
            stroke.setShader(null);
            stroke.setStrokeWidth(30);
            stroke.setColor(TRACK);
            c.drawArc(rect, 135, 270, false, stroke);
            int tc = thermal(temp);
            stroke.setColor(tc);
            float sweep = Math.max(1.5f, 270 * Math.min(100, use) / 100f);
            c.drawArc(rect, 135, sweep, false, stroke);
            // soft glow under the arc
            stroke.setStrokeWidth(52);
            stroke.setColor(alpha(tc, 40));
            c.drawArc(rect, 135, sweep, false, stroke);

            txt(c, label, cx, cy - 78, 44, st.accent, bold, Paint.Align.CENTER);
            txt(c, temp(temp), cx + 12, cy + 42, 132, BRIGHT, bold, Paint.Align.CENTER);
            txt(c, Math.round(use) + "%", cx, cy + 118, 54, MID, regular, Paint.Align.CENTER);

            float gx = x + 480;
            txt(c, ellipsize(name, 40, 1040), gx, y + 74, 40, BRIGHT, bold, Paint.Align.LEFT);
            txt(c, stats, gx, y + 124, 34, MID, regular, Paint.Align.LEFT);
            drawGraph(c, gx, y + 150, x + 1500, y + 340, hUse, hTemp, scroll);
        }

        String ellipsize(String s, float size, float max) {
            text.setTypeface(bold);
            text.setTextSize(size);
            if (text.measureText(s) <= max) return s;
            while (s.length() > 1 && text.measureText(s + "…") > max) s = s.substring(0, s.length() - 1);
            return s + "…";
        }

        void drawGraph(Canvas c, float l, float tp, float rt, float b, Hist use, Hist temp, float scroll) {
            fill.setColor(0xFF07080B);
            rect.set(l, tp, rt, b);
            c.drawRoundRect(rect, 14, 14, fill);
            stroke.setShader(null);
            stroke.setStrokeWidth(1.5f);
            stroke.setColor(GRID);
            for (int i = 1; i < 4; i++) {
                float gy = tp + (b - tp) * i / 4f;
                c.drawLine(l + 8, gy, rt - 8, gy, stroke);
            }
            c.save();
            c.clipRect(l, tp, rt, b);
            float step = (rt - l) / (HISTORY - 2);
            float shift = -scroll * step;
            // usage: filled area in the accent colour
            plot(c, use, l + shift, step, tp + 6, b - 4, 0, 100, true, st.accent);
            // temperature: a line in its own colour, 20..100 C
            plot(c, temp, l + shift, step, tp + 6, b - 4, 20, 100, false, thermal(temp.v[HISTORY - 1]));
            c.restore();
            txt(c, "USAGE", l + 16, tp + 30, 22, alpha(st.accent, 220), bold, Paint.Align.LEFT);
            txt(c, "TEMP", l + 100, tp + 30, 22, alpha(thermal(temp.v[HISTORY - 1]), 220), bold, Paint.Align.LEFT);
            txt(c, "LAST 2 MIN", rt - 16, tp + 30, 22, DIM, bold, Paint.Align.RIGHT);
        }

        void plot(Canvas c, Hist h, float x0, float step, float top, float bot, float lo, float hi,
                  boolean area, int color) {
            if (h.n < 2) return;
            path.reset();
            int first = HISTORY - h.n;
            for (int i = first; i < HISTORY; i++) {
                float f = Math.max(0, Math.min(1, (h.v[i] - lo) / (hi - lo)));
                float px = x0 + (i - 1) * step, py = bot - f * (bot - top);
                if (i == first) path.moveTo(px, py); else path.lineTo(px, py);
            }
            if (area) {
                float lastX = x0 + (HISTORY - 2) * step, firstX = x0 + (first - 1) * step;
                Path a = new Path(path);
                a.lineTo(lastX, bot);
                a.lineTo(firstX, bot);
                a.close();
                fill.setShader(new LinearGradient(0, top, 0, bot, alpha(color, 110), alpha(color, 8),
                        Shader.TileMode.CLAMP));
                c.drawPath(a, fill);
                fill.setShader(null);
            }
            stroke.setStrokeWidth(area ? 3 : 4);
            stroke.setColor(area ? alpha(color, 230) : color);
            c.drawPath(path, stroke);
        }

        void drawCores(Canvas c, float l, float tp, float rt, float b, float[] cores) {
            if (cores.length == 0) return;
            int n = cores.length;
            float gap = n > 24 ? 6 : 10, w = (rt - l - gap * (n - 1)) / n;
            for (int i = 0; i < n; i++) {
                float x = l + i * (w + gap);
                fill.setColor(TRACK);
                rect.set(x, tp, x + w, b);
                c.drawRoundRect(rect, 4, 4, fill);
                float f = Math.max(0, Math.min(1, cores[i] / 100f));
                if (f > 0.005f) {
                    fill.setColor(thermal(35 + f * 57));
                    rect.set(x, b - (b - tp) * f, x + w, b);
                    c.drawRoundRect(rect, 4, 4, fill);
                }
            }
        }

        void drawBar(Canvas c, float l, float y, float rt, String label, float f, String value, int color) {
            txt(c, label, l, y - 14, 26, DIM, bold, Paint.Align.LEFT);
            txt(c, value, rt, y - 14, 26, MID, regular, Paint.Align.RIGHT);
            fill.setColor(TRACK);
            rect.set(l, y, rt, y + 22);
            c.drawRoundRect(rect, 11, 11, fill);
            f = Math.max(0, Math.min(1, f));
            if (f > 0.003f) {
                fill.setColor(color);
                rect.set(l, y, l + (rt - l) * f, y + 22);
                c.drawRoundRect(rect, 11, 11, fill);
            }
        }

        void drawStrip(Canvas c, long now, float mem, float disk, float scroll) {
            State s = st;
            float l = SPLIT + 64, rt = W - 70, cx = (l + rt) / 2;
            if (!s.tz.equals(tzApplied)) {
                TimeZone zone = TimeZone.getTimeZone(s.tz);
                hm.setTimeZone(zone); sec.setTimeZone(zone); day.setTimeZone(zone);
                tzApplied = s.tz;
            }
            Date d = new Date(now + s.hostClockOffset);
            txt(c, hm.format(d), cx - 30, 210, 168, BRIGHT, light, Paint.Align.CENTER);
            txt(c, sec.format(d), rt, 210, 50, DIM, light, Paint.Align.RIGHT);
            txt(c, day.format(d).toUpperCase(Locale.US), cx, 276, 44, s.accent, bold, Paint.Align.CENTER);

            drawBar(c, l, 380, rt, "MEMORY", mem,
                    String.format(Locale.US, "%.1f / %.0f GB", s.memUsed / 1024f, s.memTotal / 1024f),
                    thermal(40 + 50 * mem));
            drawBar(c, l, 480, rt, "DISK", disk,
                    String.format(Locale.US, "%.0f / %.0f GB", s.diskUsed, s.diskTotal), 0xFF8B5CF6);

            // network: two mirrored sparklines around a centre line
            float tp = 560, b = 720, mid = (tp + b) / 2;
            txt(c, "NETWORK", l, tp - 14, 26, DIM, bold, Paint.Align.LEFT);
            txt(c, "↑ " + rate(s.up) + "   ↓ " + rate(s.down), rt, tp - 14, 26, MID, regular, Paint.Align.RIGHT);
            fill.setColor(0xFF07080B);
            rect.set(l, tp, rt, b);
            c.drawRoundRect(rect, 14, 14, fill);
            float peak = Math.max(s.hUp.max(16), s.hDown.max(16));
            float step = (rt - l) / (HISTORY - 2);
            c.save();
            c.clipRect(l, tp, rt, b);
            plot(c, s.hUp, l - scroll * step, step, tp + 4, mid, 0, peak, true, 0xFF22D3EE);
            c.scale(1, -1, 0, mid);
            plot(c, s.hDown, l - scroll * step, step, tp + 4, mid, 0, peak, true, 0xFF34D399);
            c.restore();

            // sensors list
            float y = 800;
            txt(c, "SENSORS", l, y, 26, DIM, bold, Paint.Align.LEFT);
            y += 50;
            int lines = 0;
            if (s.memTemp > 0) { sensor(c, l, rt, y, "RAM", temp(s.memTemp), thermal(s.memTemp)); y += 46; lines++; }
            if (s.diskTemp > 0) { sensor(c, l, rt, y, "SSD", temp(s.diskTemp), thermal(s.diskTemp)); y += 46; lines++; }
            if (s.boardTemp > 0) { sensor(c, l, rt, y, "Board", temp(s.boardTemp), thermal(s.boardTemp)); y += 46; lines++; }
            for (int i = 0; i < s.fanNames.length && lines < 5; i++, lines++) {
                if (s.fanVals[i] <= 0) { lines--; continue; }
                sensor(c, l, rt, y, s.fanNames[i], Math.round(s.fanVals[i]) + " rpm", MID);
                y += 46;
            }
            if (!s.host.isEmpty()) {
                txt(c, ellipsize(s.host, 30, 340), l, 1032, 30, DIM, regular, Paint.Align.LEFT);
                if (s.uptimeS > 0)
                    txt(c, "up " + fmtUptime(s.uptimeS), rt, 1032, 30, DIM, regular, Paint.Align.RIGHT);
            }
        }

        static String fmtUptime(long s) {
            long d = s / 86400, h = s / 3600 % 24, m = s / 60 % 60;
            return d > 0 ? d + "d " + h + "h" : h > 0 ? h + "h " + m + "m" : m + "m";
        }

        void sensor(Canvas c, float l, float rt, float y, String name, String value, int color) {
            txt(c, ellipsize(name, 34, 300), l, y, 34, MID, regular, Paint.Align.LEFT);
            txt(c, value, rt, y, 34, color, bold, Paint.Align.RIGHT);
        }
    }
}
