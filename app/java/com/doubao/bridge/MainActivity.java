package com.doubao.bridge;

import android.app.Activity;
import android.app.DownloadManager;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.view.ViewGroup;
import android.webkit.ConsoleMessage;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.util.Log;
import android.widget.Toast;

/**
 * 帮帮豆包 —— WebView 壳
 * 页面为 assets/index.html，通过 JS 接口处理文件下载（桥接服务的 /api/download）。
 */
public class MainActivity extends Activity {

    private WebView web;
    private PermissionRequest pendingCameraRequest = null;
    private static final int REQ_CAMERA = 1001;
    private static final int REQ_FILE = 1002;
    private ValueCallback<Uri[]> filePathCallback = null;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        // 关键：页面来自 file://，必须允许它跨域访问 https:// 桥接服务，
        // 否则 fetch 会被 WebView 同源策略拦截并报 "Failed to fetch"。
        if (Build.VERSION.SDK_INT >= 16) {
            try { s.setAllowUniversalAccessFromFileURLs(true); } catch (Throwable t) { }
        }
        s.setLoadWithOverviewMode(false);
        s.setTextZoom(100);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        if (Build.VERSION.SDK_INT >= 29) {
            s.setForceDark(WebSettings.FORCE_DARK_OFF);
        }
        web.setBackgroundColor(0xfff4f5f7);

        web.setWebViewClient(new WebViewClient());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage cm) {
                Log.i("DBBRIDGE", cm.message() + " @" + cm.lineNumber());
                return true;
            }
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                // 扫码需要摄像头；仅授权摄像头资源
                String[] r = request.getResources();
                boolean cameraOnly = true;
                for (String res : r) {
                    if (!PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(res)) cameraOnly = false;
                }
                if (cameraOnly) {
                    if (checkSelfPermission(android.Manifest.permission.CAMERA)
                            == PackageManager.PERMISSION_GRANTED) {
                        request.grant(r);
                    } else {
                        pendingCameraRequest = request;
                        requestPermissions(new String[]{android.Manifest.permission.CAMERA}, REQ_CAMERA);
                    }
                } else {
                    request.deny();
                }
            }

            // 关键：让 <input type="file"> 能真正打开系统文件选择器。
            // WebView 默认不处理文件选择，缺这个回调时点「选择文件」毫无反应。
            @Override
            public boolean onShowFileChooser(WebView webView,
                                             ValueCallback<Uri[]> filePathCallback,
                                             FileChooserParams fileChooserParams) {
                if (MainActivity.this.filePathCallback != null) {
                    MainActivity.this.filePathCallback.onReceiveValue(null);
                }
                MainActivity.this.filePathCallback = filePathCallback;
                try {
                    Intent intent = fileChooserParams.createIntent();
                    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                    startActivityForResult(intent, REQ_FILE);
                    return true;
                } catch (Exception e) {
                    MainActivity.this.filePathCallback = null;
                    Toast.makeText(MainActivity.this, "无法打开文件选择器：" + e.getMessage(),
                            Toast.LENGTH_SHORT).show();
                    return false;
                }
            }
        });

        // JS 接口：把下载交给系统 DownloadManager
        web.addJavascriptInterface(new JsApi(), "Native");

        // 兜底：普通链接下载也走 DownloadManager
        web.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String ua, String cd, String mime, long len) {
                doDownload(url, cd, "helpdoubao");
            }
        });

        setContentView(web, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.loadUrl("file:///android_asset/index.html");
    }

    public class JsApi {
        @JavascriptInterface
        public void download(String url, String name) {
            doDownload(url, name, "");
        }

        @JavascriptInterface
        public void downloadTo(String url, String name, String subdir) {
            doDownload(url, name, subdir);
        }

        /** 打开系统「下载」页面，里面就是 helpdoubao 接收文件夹。 */
        @JavascriptInterface
        public void openRecvFolder() {
            try {
                Intent it = new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS);
                it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(it);
            } catch (Exception e) {
                Log.e("DBBRIDGE", "open downloads failed: " + e.getMessage());
                Toast.makeText(MainActivity.this,
                        "请打开「文件管理 → 下载 → helpdoubao」", Toast.LENGTH_LONG).show();
            }
        }

        /** 返回接收目录在手机上的真实绝对路径，供界面显示。 */
        @JavascriptInterface
        public String getRecvPath() {
            try {
                return Environment.getExternalStoragePublicDirectory(
                        Environment.DIRECTORY_DOWNLOADS).getAbsolutePath() + "/helpdoubao/";
            } catch (Exception e) {
                return "Download/helpdoubao/";
            }
        }
    }

    private void doDownload(String url, String name, String subdir) {
        try {
            String fn = (name == null || name.trim().isEmpty())
                    ? URLUtil.guessFileName(url, null, null) : name;
            // 去掉路径分隔符，只保留文件名，防止子目录穿越
            fn = fn.replace("/", "_").replace("\\", "_");
            String rel = (subdir == null || subdir.trim().isEmpty())
                    ? fn : (subdir.replace("/", "_").replace("\\", "_") + "/" + fn);
            DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
            req.setTitle(fn);
            // 通知栏里直接写明落地目录，避免「发完找不到存哪了」
            req.setDescription("帮帮豆包 · 保存到 Download/helpdoubao/ · " + fn);
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, rel);
            // 允许移动网络下载（局域网/公网都可能走数据网络）
            req.setAllowedNetworkTypes(DownloadManager.Request.NETWORK_WIFI |
                    DownloadManager.Request.NETWORK_MOBILE);
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            dm.enqueue(req);
        } catch (Exception e) {
            Log.e("DBBRIDGE", "download failed: " + e.getMessage());
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_FILE && filePathCallback != null) {
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                // 多选
                ClipData clip = data.getClipData();
                if (clip != null && clip.getItemCount() > 0) {
                    results = new Uri[clip.getItemCount()];
                    for (int i = 0; i < clip.getItemCount(); i++) {
                        results[i] = clip.getItemAt(i).getUri();
                    }
                } else if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                }
            }
            filePathCallback.onReceiveValue(results);
            filePathCallback = null;
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_CAMERA) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                if (pendingCameraRequest != null) {
                    pendingCameraRequest.grant(pendingCameraRequest.getResources());
                    pendingCameraRequest = null;
                }
            } else {
                Toast.makeText(this, "需要摄像头权限才能扫码", Toast.LENGTH_SHORT).show();
                if (pendingCameraRequest != null) { pendingCameraRequest.deny(); pendingCameraRequest = null; }
            }
        }
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
