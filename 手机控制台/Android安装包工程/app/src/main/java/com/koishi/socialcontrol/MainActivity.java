package com.koishi.socialcontrol;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.text.InputType;

import java.util.Locale;

public final class MainActivity extends Activity {
    private static final String PREFS = "koishi_control";
    private static final String URL_KEY = "server_url";
    private static final String RELAY_KEY = "relay_key";
    private WebView webView;
    private String serverUrl;
    private String relayKey;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setStatusBarColor(Color.rgb(16, 24, 39));
        getWindow().setNavigationBarColor(Color.rgb(16, 24, 39));
        serverUrl = getPreferences(MODE_PRIVATE).getString(URL_KEY, "");
        relayKey = getPreferences(MODE_PRIVATE).getString(RELAY_KEY, "");
        if (RemotePanel.configured(this)) {
            new RemotePanel(this, this::showConnection).show();
        } else if (isAllowed(serverUrl)) showControl(); else showConnection();
    }

    private static boolean isAllowed(String input) {
        try {
            Uri uri = Uri.parse(input.trim());
            String host = uri.getHost();
            String h = host == null ? "" : host.toLowerCase(Locale.ROOT);
            boolean privateTailnet = h.endsWith(".ts.net") && h.length() > ".ts.net".length();
            boolean cloudRelay = h.matches("koishi-control-relay\\.[a-z0-9-]+\\.workers\\.dev");
            return "https".equalsIgnoreCase(uri.getScheme())
                && (privateTailnet || cloudRelay)
                && (uri.getPort() == -1 || uri.getPort() == 443)
                && uri.getUserInfo() == null
                && (uri.getPath() == null || uri.getPath().isEmpty() || "/".equals(uri.getPath()))
                && uri.getQuery() == null && uri.getFragment() == null;
        } catch (Exception ignored) {
            return false;
        }
    }

    private static boolean isCloud(String input) {
        try {
            String host = Uri.parse(input).getHost();
            return host != null && host.toLowerCase(Locale.ROOT)
                .matches("koishi-control-relay\\.[a-z0-9-]+\\.workers\\.dev");
        } catch (Exception ignored) {
            return false;
        }
    }

    private void showConnection() {
        if (webView != null) {
            ((ViewGroup) webView.getParent()).removeView(webView);
            webView.destroy();
            webView = null;
        }
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(28, 44, 28, 28);
        layout.setBackgroundColor(Color.rgb(16, 24, 39));
        TextView title = new TextView(this);
        title.setText("恋恋 · 社交机器人");
        title.setTextSize(26);
        title.setTextColor(Color.rgb(220, 247, 226));
        layout.addView(title);
        TextView detail = new TextView(this);
        detail.setText("手机只需安装这个应用。外出连接需要先配置固定云端入口；配置好后，在下方填入地址和连接密钥。旧版 Tailscale 地址也能继续使用。\n\n应用不会打开外部网页，也不会控制弹幕游戏。");
        detail.setTextColor(Color.rgb(184, 207, 194));
        detail.setTextSize(16);
        detail.setPadding(0, 24, 0, 22);
        layout.addView(detail);
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setTextColor(Color.WHITE);
        input.setHintTextColor(Color.LTGRAY);
        input.setHint("https://koishi-control-relay.你的账号.workers.dev");
        input.setText(serverUrl);
        layout.addView(input, new LinearLayout.LayoutParams(-1, -2));
        EditText keyInput = new EditText(this);
        keyInput.setSingleLine(true);
        keyInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        keyInput.setTextColor(Color.WHITE);
        keyInput.setHintTextColor(Color.LTGRAY);
        keyInput.setHint("云端连接密钥（旧版地址无需填写）");
        keyInput.setText(relayKey);
        layout.addView(keyInput, new LinearLayout.LayoutParams(-1, -2));
        Button connect = new Button(this);
        connect.setText("连接控制台");
        LinearLayout.LayoutParams buttonParams = new LinearLayout.LayoutParams(-1, -2);
        buttonParams.topMargin = 20;
        layout.addView(connect, buttonParams);
        connect.setOnClickListener(v -> {
            String value = input.getText().toString().trim();
            if (!isAllowed(value)) {
                input.setError("请输入控制台的 HTTPS 云端地址或旧版 .ts.net 地址");
                return;
            }
            String key = keyInput.getText().toString().trim();
            if (isCloud(value) && !key.matches("[A-Za-z0-9_-]{32,128}")) {
                keyInput.setError("请填入电脑端生成的连接密钥");
                return;
            }
            serverUrl = "https://" + Uri.parse(value).getHost().toLowerCase(Locale.ROOT) + "/";
            relayKey = isCloud(serverUrl) ? key : "";
            getPreferences(MODE_PRIVATE).edit().putString(URL_KEY, serverUrl)
                .putString(RELAY_KEY, relayKey).apply();
            showControl();
        });
        setContentView(layout);
    }

    private void showControl() {
        LinearLayout frame = new LinearLayout(this);
        frame.setOrientation(LinearLayout.VERTICAL);
        frame.setBackgroundColor(Color.rgb(16, 24, 39));
        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(14, 0, 8, 0);
        TextView label = new TextView(this);
        label.setText("恋恋控制台");
        label.setTextColor(Color.rgb(220, 247, 226));
        label.setTextSize(16);
        bar.addView(label, new LinearLayout.LayoutParams(0, 48, 1));
        Button retry = new Button(this);
        retry.setText("刷新");
        bar.addView(retry);
        Button settings = new Button(this);
        settings.setText("地址");
        bar.addView(settings);
        frame.addView(bar);
        webView = new WebView(this);
        WebSettings webSettings = webView.getSettings();
        webSettings.setJavaScriptEnabled(true);
        webSettings.setJavaScriptCanOpenWindowsAutomatically(false);
        webSettings.setDomStorageEnabled(true);
        webSettings.setAllowFileAccess(false);
        webSettings.setAllowContentAccess(false);
        webSettings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        webSettings.setSafeBrowsingEnabled(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, false);
        webView.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !sameServer(request.getUrl());
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    new AlertDialog.Builder(MainActivity.this)
                        .setTitle("暂时连不上电脑")
                        .setMessage("请检查电脑是否开机、控制台是否运行，以及云端入口是否已配置并在线。旧版地址还需检查 Tailscale。")
                        .setPositiveButton("重试", (dialog, which) -> view.reload())
                        .setNegativeButton("修改地址", (dialog, which) -> showConnection())
                        .show();
                }
            }
        });
        frame.addView(webView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        retry.setOnClickListener(v -> webView.reload());
        settings.setOnClickListener(v -> showConnection());
        setContentView(frame);
        if (isCloud(serverUrl) && relayKey != null && !relayKey.isEmpty()) {
            final WebView currentWebView = webView;
            CookieManager.getInstance().setAcceptCookie(true);
            CookieManager.getInstance().setCookie(serverUrl,
                "__Host-koishi_relay=" + relayKey + "; Secure; HttpOnly; SameSite=Strict; Path=/",
                success -> {
                    if (webView != currentWebView) return;
                    if (Boolean.TRUE.equals(success)) {
                        currentWebView.loadUrl(serverUrl);
                    } else {
                        new AlertDialog.Builder(MainActivity.this)
                            .setTitle("连接密钥未保存")
                            .setMessage("请检查云端地址和密钥，再重新连接。")
                            .setPositiveButton("返回设置", (dialog, which) -> showConnection())
                            .show();
                    }
                });
        } else {
            webView.loadUrl(serverUrl);
        }
    }

    private boolean sameServer(Uri candidate) {
        Uri expected = Uri.parse(serverUrl);
        return "https".equalsIgnoreCase(candidate.getScheme())
            && expected.getHost() != null && expected.getHost().equalsIgnoreCase(candidate.getHost())
            && (candidate.getPort() == -1 || candidate.getPort() == 443)
            && candidate.getUserInfo() == null;
    }

    @Override public void onBackPressed() {
        if (webView != null && webView.canGoBack()) webView.goBack();
        else if (webView != null) showConnection();
        else super.onBackPressed();
    }
}
