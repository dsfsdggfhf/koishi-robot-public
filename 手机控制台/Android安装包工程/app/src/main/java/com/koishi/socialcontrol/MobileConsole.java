package com.koishi.socialcontrol;

import android.app.Activity;
import android.os.Bundle;
import android.widget.FrameLayout;
import android.util.Base64;
import android.net.Uri;
import android.webkit.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.concurrent.*;
import org.json.JSONObject;

/** An offline, APK-only WebView. The remote connection transports typed data, never HTML. */
public final class MobileConsole extends Activity {
    private static final String ORIGIN="https://console.invalid";
    private WebView page;
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private final Semaphore pending=new Semaphore(3);
    private boolean local(Uri uri) {
        return "https".equals(uri.getScheme()) && "console.invalid".equals(uri.getHost())
            && uri.getPort()==-1 && uri.getUserInfo()==null && uri.getQuery()==null;
    }
    private WebResourceResponse asset(Uri uri) {
        String path=uri.getPath();
        if (local(uri) && path!=null && path.matches("/(index\\.html|gallery(?:\\.html|\\.css)?|app\\.css|app\\.js|catalog\\.js|icon\\.svg|koishi-[a-z-]+\\.png)")) {
            String name=path.equals("/gallery")?"gallery.html":path.substring(1);
            String type=name.endsWith(".png")?"image/png":name.endsWith(".svg")?"image/svg+xml":
                name.endsWith(".js")?"application/javascript":name.endsWith(".css")?"text/css":"text/html";
            try {
                return new WebResourceResponse(type,"utf-8",200,"OK",
                    Collections.singletonMap("Content-Security-Policy",
                        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'none'; object-src 'none'; form-action 'none'; base-uri 'none'"),
                    getAssets().open("dashboard/"+name));
            } catch (IOException ignored) { }
        }
        return new WebResourceResponse("text/plain","utf-8",new ByteArrayInputStream(new byte[0]));
    }
    private void resolve(int id, String answer) {
        String js="window.resolveConsole && window.resolveConsole("+id+","+JSONObject.quote(answer)+")";
        runOnUiThread(()->{ if (page!=null && !isFinishing()) page.evaluateJavascript(js,null); });
    }
    public final class Bridge {
        @JavascriptInterface public void closeConsole() { runOnUiThread(()->finish()); }
        @JavascriptInterface public void request(int id,String data) {
            if(data==null || data.length()>700 || !pending.tryAcquire()) {
                resolve(id,"{\"error\":\"请等前一项完成后再操作。\"}"); return;
            }
            try {
                worker.execute(()->{
                    try {
                        String encoded=Base64.encodeToString(data.getBytes(StandardCharsets.UTF_8),
                            Base64.NO_WRAP|Base64.URL_SAFE|Base64.NO_PADDING);
                        JSONObject result=new DeviceLink(MobileConsole.this).request(MobileConsole.this,"panel:"+encoded);
                        JSONObject body=result.optJSONObject("data");
                        resolve(id,body==null?"{\"error\":\"其他操作进行中，请稍后刷新。\"}":body.toString());
                    } catch (Exception | LinkageError e) {
                        resolve(id,"{\"error\":\"连接中断或结果未确认，请刷新后再操作。\"}");
                    } finally { pending.release(); }
                });
            } catch (RejectedExecutionException e) { pending.release(); }
        }
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        page=new WebView(this);
        FrameLayout frame=new FrameLayout(this);
        frame.setBackgroundColor(0xff111d2c);
        frame.addView(page,new FrameLayout.LayoutParams(-1,-1));
        frame.setOnApplyWindowInsetsListener((v,insets)->{
            v.setPadding(0,insets.getSystemWindowInsetTop(),0,insets.getSystemWindowInsetBottom());
            return insets;
        });
        WebSettings settings=page.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        page.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest req) {
                return !local(req.getUrl()) || !req.isForMainFrame();
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view,WebResourceRequest req) {
                return asset(req.getUrl());
            }
        });
        page.setWebChromeClient(new WebChromeClient());
        page.addJavascriptInterface(new Bridge(),"KoishiDevice");
        setContentView(frame);
        page.loadUrl(ORIGIN+"/index.html"+(getIntent().getBooleanExtra("comments",false)?"#comments":""));
    }
    @Override public void onBackPressed() {
        if(page!=null && page.canGoBack()) page.goBack(); else super.onBackPressed();
    }
    @Override public void onDestroy() {
        worker.shutdownNow();
        if(page!=null) {
            page.removeJavascriptInterface("KoishiDevice");
            page.destroy();
            page=null;
        }
        super.onDestroy();
    }
}
