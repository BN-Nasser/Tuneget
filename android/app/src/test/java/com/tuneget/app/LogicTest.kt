package com.tuneget.app

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class LogicTest {

    @Test
    fun versionCompare() {
        assertEquals(0, Updater.compareVersions("1.0.0", "1.0.0"))
        assertEquals(1, Updater.compareVersions("1.0.1", "1.0.0"))
        assertEquals(-1, Updater.compareVersions("1.0.0", "1.0.1"))
        assertEquals(1, Updater.compareVersions("1.1.0", "1.0.9"))
        assertEquals(1, Updater.compareVersions("v2.0", "1.9.9"))
        assertEquals(-1, Updater.compareVersions("1.0", "1.0.1"))
    }

    @Test
    fun cleanFileName() {
        assertEquals("a_b", Engine.clean("a/b"))
        assertEquals("a_b", Engine.clean("a:b"))
        assertEquals("untitled", Engine.clean(""))
        assertEquals("untitled", Engine.clean(null))
        assertTrue(Engine.clean("x".repeat(200)).length <= 120)
        assertEquals("name", Engine.clean("name. "))
    }

    @Test
    fun sizeLabel() {
        assertEquals("size unknown", Engine.sizeLabel(0))
        assertEquals("512.0 B", Engine.sizeLabel(512))
        assertEquals("1.0 KB", Engine.sizeLabel(1024))
        assertEquals("1.5 MB", Engine.sizeLabel(1572864))
        assertEquals("2.0 GB", Engine.sizeLabel(2147483648L))
    }

    @Test
    fun importListParsing() {
        val (urls, res) = LocalServer.parseImportList("# comment\nhttps://a.com/x\nnot a link\n\nhttps://b.com/y\n")
        assertEquals(listOf("https://a.com/x", "https://b.com/y"), urls)
        assertEquals(3, res.length())
        var invalid = 0
        for (i in 0 until res.length()) {
            if (res.getJSONObject(i).getString("status") == "invalid") invalid++
        }
        assertEquals(1, invalid)
    }

    @Test
    fun spotifyLinkDetection() {
        assertTrue(Spotify.isSpotify("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=x"))
        assertTrue(Spotify.isSpotify("https://open.spotify.com/intl-eg/track/0VjIjW4GlUZAMYd2vXMi3b"))
        assertTrue(Spotify.isSpotify("https://open.spotify.com/album/4LH4d3cOWNNsVw41Gqt2kv"))
        assertFalse(Spotify.isSpotify("https://www.youtube.com/watch?v=BaW_jenozKc"))
        assertFalse(Spotify.isSpotify("spotify.com.evil.example/track/123"))
    }

    @Test
    fun spotifyEmbedParse() {
        // fixture captured from the real public embed page (Today's Top Hits, Nov 29 2026)
        val fixture = javaClass.getResource("/spotify_embed_nextdata.json")!!.readText()
        val entity = JSONObject(fixture).getJSONObject("props").getJSONObject("pageProps")
            .getJSONObject("state").getJSONObject("data").getJSONObject("entity")
        assertEquals("playlist", entity.getString("type"))
        assertEquals("Today’s Top Hits", entity.getString("name"))
        val tl = entity.getJSONArray("trackList")
        assertTrue(tl.length() > 0)
        val t0 = tl.getJSONObject(0)
        assertTrue(t0.getString("title").isNotEmpty())
        assertTrue(t0.getString("subtitle").isNotEmpty())
    }

    @Test
    fun botCheckDetection() {
        assertTrue(Engine.isBotCheck("Sign in to confirm you're not a bot"))
        assertTrue(Engine.isBotCheck("ERROR: Sign in to confirm you are not a bot"))
        assertTrue(Engine.isBotCheck("Please confirm you are not a bot"))
        assertFalse(Engine.isBotCheck("Video unavailable"))
        assertFalse(Engine.isBotCheck("Connection timed out"))
    }

    @Test
    fun transientDetection() {
        assertTrue(Engine.isTransient("Connection timed out after 30s"))
        assertTrue(Engine.isTransient("HTTP Error 503: Service Unavailable"))
        assertTrue(Engine.isTransient("urlopen error [Errno -2] Name or service not known"))
        assertFalse(Engine.isTransient("Sign in to confirm you're not a bot"))
        assertFalse(Engine.isTransient("This video is private"))
    }

    @Test
    fun explainErrorHasFix() {
        val bot = Engine.explainError(RuntimeException("Sign in to confirm you're not a bot"))
        assertTrue(bot.contains("FIX:"))
        assertTrue(bot.contains("cookies.txt"))
        val priv = Engine.explainError(RuntimeException("This video is private"))
        assertTrue(priv.contains("FIX:"))
        val net = Engine.explainError(RuntimeException("Connection timed out"))
        assertTrue(net.contains("FIX:"))
        // never empty, never just the raw message without context for known kinds
        assertTrue(Engine.explainError(RuntimeException("weird unknown failure")).isNotEmpty())
    }

    @Test
    fun parseSection() {
        assertEquals(90.0 to 300.0, Engine.parseSection("1:30-5:00"))
        assertEquals(0.0 to 60.0, Engine.parseSection("0-60"))
        assertEquals(3600.0 to 3720.0, Engine.parseSection("1:00:00-1:02:00"))
        assertNull(Engine.parseSection("5:00-1:00"))  // end before start
        assertNull(Engine.parseSection("garbage"))
        assertNull(Engine.parseSection("1:30"))        // no dash
    }

    @Test
    fun sponsorBlockArgs() {
        assertEquals(
            listOf("--sponsorblock-mark" to "sponsor,intro"),
            Engine.sponsorBlockArgs("mark", listOf("sponsor", "intro"))
        )
        assertEquals(
            listOf("--sponsorblock-remove" to "sponsor"),
            Engine.sponsorBlockArgs("remove", listOf("sponsor"))
        )
        assertEquals(
            listOf("--sponsorblock-chapter" to null, "--sponsorblock-mark" to "sponsor"),
            Engine.sponsorBlockArgs("chapter", listOf("sponsor"))
        )
        assertTrue(Engine.sponsorBlockArgs("off", listOf("sponsor")).isEmpty())
        // unknown categories fall back to the defaults
        assertEquals(
            listOf("--sponsorblock-mark" to "sponsor,intro,outro,selfpromo,interaction"),
            Engine.sponsorBlockArgs("mark", listOf("bogus"))
        )
    }

    @Test
    fun extraArgsBlocklist() {
        val extra = JSONObject().apply {
            put("sleep_interval", 5)
            put("concurrent_fragments", 8)
            put("extractor_args", "youtube:player_client=web")
            put("cookiefile", "/tmp/c.txt")
            put("outtmpl", "/tmp/x")
            put("no_check_certificate", true)
        }
        val opts = Engine.extraArgsToOptions(extra)
        val keys = opts.map { it.first }
        assertTrue("--sleep-interval" in keys)
        assertTrue("--concurrent-fragments" in keys)
        assertTrue("--no-check-certificate" in keys)
        assertFalse("--extractor-args" in keys)
        assertFalse("--cookiefile" in keys)
        assertFalse("--outtmpl" in keys)
    }

    @Test
    fun clientChainOrder() {
        assertEquals(listOf("android", "tv", "mweb", "ios", null), Engine.CLIENT_CHAIN)
        assertEquals("1.0.5", App.VERSION)
    }
}
