package dev.xboxpad.app

import android.annotation.SuppressLint
import android.content.Context
import android.content.SharedPreferences
import android.graphics.Color
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import java.net.URI
import java.net.URLDecoder
import java.net.URLEncoder

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var setupPanel: View
    private lateinit var hostInput: EditText
    private lateinit var tokenInput: EditText
    private lateinit var setupError: TextView

    private val prefs: SharedPreferences by lazy {
        getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    }

    private val barcodeLauncher = registerForActivityResult(ScanContract()) { result ->
        val contents = result.contents
        if (!contents.isNullOrBlank()) {
            hostInput.setText(contents)
            tokenInput.setText("")
            connect()
        }
    }

    private var pageFailed = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        webView = findViewById(R.id.webView)
        setupPanel = findViewById(R.id.setupPanel)
        hostInput = findViewById(R.id.hostInput)
        tokenInput = findViewById(R.id.tokenInput)
        setupError = findViewById(R.id.setupError)
        val connectButton: Button = findViewById(R.id.connectButton)
        val scanButton: Button = findViewById(R.id.scanButton)

        configureWebView()

        connectButton.setOnClickListener { connect() }
        scanButton.setOnClickListener { launchScanner() }
        hostInput.setText(prefs.getString(KEY_HOST, "").orEmpty())
        tokenInput.setText(prefs.getString(KEY_TOKEN, "").orEmpty())

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (webView.visibility == View.VISIBLE) {
                    confirmDisconnect()
                } else {
                    finish()
                }
            }
        })

        val savedUrl = prefs.getString(KEY_URL, "").orEmpty()
        if (savedUrl.isNotBlank()) {
            pageFailed = false
            showWeb()
            webView.loadUrl(savedUrl)
        } else {
            val savedHost = prefs.getString(KEY_HOST, "").orEmpty()
            if (savedHost.isNotBlank()) {
                connect()
            } else {
                showSetup(null)
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun configureWebView() {
        webView.setBackgroundColor(Color.parseColor("#0b0e11"))
        webView.isVerticalScrollBarEnabled = false
        webView.isHorizontalScrollBarEnabled = false
        webView.overScrollMode = View.OVER_SCROLL_NEVER

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            setSupportZoom(false)
            builtInZoomControls = false
            displayZoomControls = false
            mediaPlaybackRequiresUserGesture = false
            cacheMode = WebSettings.LOAD_NO_CACHE
            userAgentString = "$userAgentString XboxPadApp/1.0"
        }

        webView.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) {
                if (pageFailed || url == "about:blank") return
                showWeb()
            }

            override fun onReceivedError(
                view: WebView,
                request: WebResourceRequest,
                error: WebResourceError
            ) {
                if (request.isForMainFrame) {
                    pageFailed = true
                    showSetup(getString(R.string.error_open))
                }
            }

            override fun onReceivedHttpError(
                view: WebView,
                request: WebResourceRequest,
                errorResponse: WebResourceResponse
            ) {
                if (request.isForMainFrame) {
                    pageFailed = true
                    showSetup(getString(R.string.error_http, errorResponse.statusCode))
                }
            }
        }
    }

    private fun connect() {
        val target = parseTarget(hostInput.text.toString(), tokenInput.text.toString())
        if (target == null) {
            setupError.text = getString(R.string.error_host)
            return
        }

        prefs.edit()
            .putString(KEY_URL, target.url)
            .putString(KEY_HOST, target.displayHost)
            .putString(KEY_TOKEN, target.token)
            .apply()
        hostInput.setText(target.displayHost)
        tokenInput.setText(target.token)
        setupError.text = ""
        pageFailed = false
        showWeb()
        webView.loadUrl(target.url)
    }

    private fun launchScanner() {
        val options = ScanOptions().apply {
            setDesiredBarcodeFormats(ScanOptions.QR_CODE)
            setPrompt(getString(R.string.scan_prompt))
            setBeepEnabled(false)
            setOrientationLocked(false)
        }
        barcodeLauncher.launch(options)
    }

    private fun confirmDisconnect() {
        // Do not leave a button held while the confirmation is on screen.
        notifyPage("xboxpad-release")
        AlertDialog.Builder(this)
            .setTitle(R.string.disconnect_title)
            .setMessage(R.string.disconnect_message)
            .setPositiveButton(R.string.disconnect_action) { _, _ -> disconnect() }
            .setNegativeButton(R.string.cancel) { _, _ -> notifyPage("xboxpad-resume") }
            .setOnCancelListener { notifyPage("xboxpad-resume") }
            .show()
    }

    private fun notifyPage(event: String) {
        if (::webView.isInitialized) {
            webView.evaluateJavascript(
                "window.dispatchEvent(new Event('$event'))",
                null
            )
        }
    }

    private fun disconnect() {
        pageFailed = false
        webView.loadUrl("about:blank")
        showSetup(null)
    }

    private fun showWeb() {
        setupPanel.visibility = View.GONE
        webView.visibility = View.VISIBLE
        // The controller must stay awake while it is on screen.
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        hideSystemBars()
    }

    private fun showSetup(message: String?) {
        webView.visibility = View.GONE
        setupPanel.visibility = View.VISIBLE
        setupError.text = message.orEmpty()
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        showSystemBars()
    }

    private fun hideSystemBars() {
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.hide(WindowInsetsCompat.Type.systemBars())
        controller.systemBarsBehavior =
            WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
    }

    private fun showSystemBars() {
        WindowInsetsControllerCompat(window, window.decorView)
            .show(WindowInsetsCompat.Type.systemBars())
    }

    override fun onResume() {
        super.onResume()
        if (::webView.isInitialized) {
            // The page releases every control while the app is in the background.
            webView.post {
                webView.evaluateJavascript(
                    "window.dispatchEvent(new Event('xboxpad-resume'))",
                    null
                )
                if (webView.visibility == View.VISIBLE) hideSystemBars()
            }
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus && ::webView.isInitialized && webView.visibility == View.VISIBLE) {
            hideSystemBars()
        }
    }

    override fun onPause() {
        if (::webView.isInitialized) {
            webView.evaluateJavascript(
                "window.dispatchEvent(new Event('xboxpad-release'))",
                null
            )
        }
        super.onPause()
    }

    override fun onDestroy() {
        if (::webView.isInitialized) {
            webView.destroy()
        }
        super.onDestroy()
    }

    private data class Target(
        val url: String,
        val displayHost: String,
        val token: String
    )

    /**
     * Accepts "192.168.1.10:8080", "192.168.1.10", or a full URL such as
     * "http://192.168.1.10:8080/?token=abc".
     */
    private fun parseTarget(rawHost: String, rawToken: String): Target? {
        var input = rawHost.trim()
        if (input.isEmpty()) return null

        if (!input.startsWith("http://", ignoreCase = true) &&
            !input.startsWith("https://", ignoreCase = true)
        ) {
            input = "http://$input"
        }

        val uri = try {
            URI(input)
        } catch (_: Exception) {
            return null
        }

        val scheme = if (input.startsWith("https://", ignoreCase = true)) "https" else "http"
        val host = uri.host ?: return null
        val defaultPort = if (scheme == "https") 443 else DEFAULT_PORT
        val port = if (uri.port > 0) uri.port else defaultPort
        val tokenFromUrl = parseQueryToken(uri.rawQuery)
        val token = tokenFromUrl.ifBlank { rawToken.trim() }
        // Keep the scheme and port in the editable value so that re-parsing it
        // after a disconnect preserves them.
        val displayHost = if (scheme == "https") {
            "https://$host:$port"
        } else {
            "$host:$port"
        }
        val base = "$scheme://$host:$port/"
        // Pass the host explicitly: the web UI otherwise prefers its saved
        // localStorage host and could connect to a previously used PC.
        val query = mutableListOf<String>()
        if (token.isNotBlank()) {
            query += "token=" + URLEncoder.encode(token, "UTF-8")
        }
        query += "host=" + URLEncoder.encode("$host:$port", "UTF-8")
        val url = base + "?" + query.joinToString("&")
        return Target(url, displayHost, token)
    }

    private fun parseQueryToken(query: String?): String {
        if (query.isNullOrBlank()) return ""
        val value = query.split("&")
            .firstOrNull { it.startsWith("token=") }
            ?.substringAfter("token=")
            ?: return ""
        return try {
            URLDecoder.decode(value, "UTF-8")
        } catch (_: Exception) {
            value
        }
    }

    companion object {
        private const val PREFS_NAME = "xboxpad"
        private const val KEY_URL = "url"
        private const val KEY_HOST = "host"
        private const val KEY_TOKEN = "token"
        private const val DEFAULT_PORT = 8080
    }
}
