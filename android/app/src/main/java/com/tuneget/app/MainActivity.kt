package com.tuneget.app

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : Activity() {

    private lateinit var webView: WebView
    private lateinit var splash: LinearLayout
    private lateinit var splashStatus: TextView
    private var fileCallback: ValueCallback<Array<Uri>>? = null
    private val scope = CoroutineScope(Dispatchers.Main)
    private var pageReady = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = App.instance

        webView = WebView(this)
        splash = buildSplash()
        val root = FrameLayout(this).apply {
            addView(webView)
            addView(splash)
        }
        setContentView(root)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mediaPlaybackRequiresUserGesture = false
        }
        webView.setBackgroundColor(Color.parseColor("#0B0D14"))
        webView.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) {
                pageReady = true
                deliverShare()
            }

            override fun shouldOverrideUrlLoading(view: WebView, url: String): Boolean {
                // keep the app UI inside; hand everything external to the browser
                if (url.startsWith(app.baseUrl())) return false
                try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) } catch (_: Exception) {}
                return true
            }
        }
        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams
            ): Boolean {
                fileCallback?.onReceiveValue(null)
                fileCallback = callback
                try {
                    startActivityForResult(
                        Intent(Intent.ACTION_GET_CONTENT).apply {
                            type = "text/*"
                            addCategory(Intent.CATEGORY_OPENABLE)
                        }, 7001
                    )
                } catch (_: Exception) {
                    fileCallback = null
                    return false
                }
                return true
            }
        }

        requestNotificationPermission()
        handleShareIntent(intent)

        scope.launch {
            app.initBackend { s -> splashStatus.text = s }
            val ok = app.ready.await()
            if (ok) {
                app.engine.listener = {
                    DownloadService.sync(app)
                    DownloadService.pushProgress(app)
                }
                splash.visibility = View.GONE
                webView.loadUrl(app.baseUrl() + "/?t=" + app.sessionToken)
                Thread { app.updater.check() }.start()
            } else {
                splashStatus.text = "Could not start the engine:\n" + (app.initError ?: "unknown error")
            }
        }
    }

    private fun buildSplash(): LinearLayout {
        val icon = ImageView(this).apply {
            setImageResource(R.mipmap.ic_launcher)
            layoutParams = LinearLayout.LayoutParams(220, 220)
        }
        val title = TextView(this).apply {
            text = "Tuneget+"
            textSize = 26f
            setTextColor(Color.parseColor("#EEF1FA"))
            gravity = Gravity.CENTER
            setPadding(0, 24, 0, 0)
        }
        splashStatus = TextView(this).apply {
            text = "Starting…"
            textSize = 14f
            setTextColor(Color.parseColor("#8B94B2"))
            gravity = Gravity.CENTER
            setPadding(32, 12, 32, 0)
        }
        val bar = ProgressBar(this).apply {
            isIndeterminate = true
            setPadding(0, 28, 0, 0)
        }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#0B0D14"))
            addView(icon); addView(title); addView(splashStatus); addView(bar)
        }
    }

    private fun requestNotificationPermission() {
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), 7002)
        }
    }

    private fun handleShareIntent(i: Intent?) {
        if (i?.action == Intent.ACTION_SEND) {
            val text = i.getStringExtra(Intent.EXTRA_TEXT)?.trim()
            if (!text.isNullOrEmpty()) App.instance.pendingShare = text
        }
    }

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        handleShareIntent(intent)
        deliverShare()
    }

    /** Push a shared link into the Link tab without touching the shared index.html. */
    private fun deliverShare() {
        val text = App.instance.pendingShare ?: return
        if (!pageReady) return
        App.instance.pendingShare = null
        val js = "javascript:(function(){try{cur='link';render();var t=document.getElementById('urls');if(t){t.value=" +
                org.json.JSONObject.quote(text + "\n") + ";t.dispatchEvent(new Event('input',{bubbles:true}));window.scrollTo(0,0)}}catch(e){}})()"
        webView.loadUrl(js)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 7001) {
            val uri = data?.data
            fileCallback?.onReceiveValue(if (uri != null) arrayOf(uri) else null)
            fileCallback = null
        }
    }

    override fun onBackPressed() {
        if (::webView.isInitialized && webView.canGoBack()) webView.goBack()
        else moveTaskToBack(true)  // downloads keep running in the foreground service
    }

    override fun onDestroy() {
        super.onDestroy()
        if (isFinishing) {
            try { webView.destroy() } catch (_: Exception) {}
        }
    }
}
