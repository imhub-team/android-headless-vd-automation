package com.example.headless;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.PixelFormat;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.view.Surface;

import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;

/**
 * Headless virtual display, run via app_process (shell uid).
 *
 * Defaults are tuned for low power draw on weak devices: 540x960 @ 160dpi.
 * Override with --width/--height/--dpi.
 *
 * Control files (default under /data/local/tmp):
 *   vd_capture.req   touch -> next frame is written as JPEG, file removed
 *   vd_stop.req      touch -> display released and process exits
 */
public final class HeadlessVD {

    private static final String NAME = "headless_vd";
    private static int W = 540;
    private static int H = 960;
    private static int DPI = 160;
    private static final int FLAG_PUBLIC = 1;
    private static final int FLAG_OWN_CONTENT_ONLY = 8;

    private static volatile boolean captureRequested = false;
    private static volatile String outPath = "/data/local/tmp/vd_shot.jpg";
    private static volatile String reqPath = "/data/local/tmp/vd_capture.req";
    private static volatile String stopPath = "/data/local/tmp/vd_stop.req";
    private static volatile int[] pixels;
    private static volatile VirtualDisplay vd;

    public static void main(String[] args) {
        int flags = FLAG_OWN_CONTENT_ONLY;
        for (int i = 0; i < args.length; i++) {
            String a = args[i];
            if ("--public".equals(a)) {
                flags = FLAG_PUBLIC | FLAG_OWN_CONTENT_ONLY;
            } else if ("--out".equals(a) && i + 1 < args.length) {
                outPath = args[++i];
            } else if ("--req".equals(a) && i + 1 < args.length) {
                reqPath = args[++i];
            } else if ("--width".equals(a) && i + 1 < args.length) {
                W = Integer.parseInt(args[++i]);
            } else if ("--height".equals(a) && i + 1 < args.length) {
                H = Integer.parseInt(args[++i]);
            } else if ("--dpi".equals(a) && i + 1 < args.length) {
                DPI = Integer.parseInt(args[++i]);
            }
        }
        try {
            android.os.Looper.prepareMainLooper();
            HandlerThread ht = new HandlerThread("headless-vd");
            ht.start();
            final Handler h = new Handler(ht.getLooper());

            final ImageReader reader = ImageReader.newInstance(W, H, PixelFormat.RGBA_8888, 1);
            reader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
                @Override
                public void onImageAvailable(ImageReader r) {
                    Image img = null;
                    try {
                        img = r.acquireLatestImage();
                        if (img != null && captureRequested) {
                            captureRequested = false;
                            try {
                                saveJpeg(img);
                                System.out.println("HEADLESS_VD_SHOT " + outPath);
                            } catch (Throwable t) {
                                System.out.println("HEADLESS_VD_SHOT_FAIL " + t);
                            }
                            System.out.flush();
                        }
                    } catch (Throwable ignored) {
                    } finally {
                        if (img != null) {
                            try { img.close(); } catch (Throwable ignored) { }
                        }
                    }
                }
            }, h);

            Surface surface = reader.getSurface();

            Class<?> at = Class.forName("android.app.ActivityThread");
            Object app = at.getMethod("systemMain").invoke(null);
            Context ctx = (Context) at.getMethod("getSystemContext").invoke(app);
            android.content.ContextWrapper wrap = new android.content.ContextWrapper(ctx) {
                @Override public String getPackageName() { return "com.android.shell"; }
                @Override public String getOpPackageName() { return "com.android.shell"; }
            };
            Constructor<DisplayManager> ctor = DisplayManager.class.getDeclaredConstructor(Context.class);
            ctor.setAccessible(true);
            DisplayManager dm = ctor.newInstance(wrap);

            Method m6 = DisplayManager.class.getMethod("createVirtualDisplay",
                    String.class, int.class, int.class, int.class, Surface.class, int.class);
            vd = (VirtualDisplay) m6.invoke(dm, NAME, W, H, DPI, surface, flags);
            int id = -1;
            try { id = vd.getDisplay().getDisplayId(); } catch (Throwable t) { }
            System.out.println("HEADLESS_VD_READY id=" + id + " size=" + W + "x" + H + " dpi=" + DPI);
            System.out.flush();

            Runtime.getRuntime().addShutdownHook(new Thread(new Runnable() {
                @Override public void run() {
                    try { if (vd != null) vd.release(); } catch (Throwable ignored) { }
                }
            }));

            File req = new File(reqPath);
            File stop = new File(stopPath);
            while (true) {
                if (stop.exists()) { stop.delete(); break; }
                if (req.exists()) { req.delete(); captureRequested = true; }
                Thread.sleep(500L);   // 空闲时几乎不占 CPU
            }
            try { vd.release(); } catch (Throwable ignored) { }
            System.out.println("HEADLESS_VD_STOPPED");
            System.out.flush();
            System.exit(0);
        } catch (Throwable t) {
            System.out.println("HEADLESS_VD_FAILED " + t);
            t.printStackTrace(System.out);
            System.out.flush();
            System.exit(3);
        }
    }

    private static void saveJpeg(Image img) throws Exception {
        Image.Plane p = img.getPlanes()[0];
        ByteBuffer buf = p.getBuffer();
        int rowStride = p.getRowStride();
        int pixelStride = p.getPixelStride();
        int w = img.getWidth();
        int hh = img.getHeight();
        if (pixels == null || pixels.length < w * hh) pixels = new int[w * hh];
        byte[] row = new byte[rowStride];
        buf.rewind();
        for (int y = 0; y < hh; y++) {
            int len = Math.min(rowStride, buf.remaining());
            buf.get(row, 0, len);
            int base = y * w;
            for (int x = 0; x < w; x++) {
                int off = x * pixelStride;
                if (off + 2 >= len) break;
                int r = row[off] & 0xff;
                int g = row[off + 1] & 0xff;
                int b = row[off + 2] & 0xff;
                int a = (pixelStride > 3 && off + 3 < len) ? (row[off + 3] & 0xff) : 0xff;
                pixels[base + x] = (a << 24) | (r << 16) | (g << 8) | b;
            }
        }
        Bitmap bmp = Bitmap.createBitmap(pixels, w, hh, Bitmap.Config.ARGB_8888);
        File tmp = new File(outPath + ".tmp");
        BufferedOutputStream os = new BufferedOutputStream(new FileOutputStream(tmp));
        try { bmp.compress(Bitmap.CompressFormat.JPEG, 80, os); } finally { os.close(); }
        File dst = new File(outPath);
        if (dst.exists()) dst.delete();
        tmp.renameTo(dst);
        bmp.recycle();
    }
}