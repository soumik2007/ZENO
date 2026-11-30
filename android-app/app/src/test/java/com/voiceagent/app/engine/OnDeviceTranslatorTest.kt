package com.voiceagent.app.engine

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class OnDeviceTranslatorTest {

    @Test
    fun fallbackTranslationHandlesBengaliAndHindiCoreCommands() {
        assertTrue(OnDeviceTranslator.fallbackRuleTranslation("ইউটিউব খোলো").contains("YouTube", ignoreCase = true))
        assertTrue(OnDeviceTranslator.fallbackRuleTranslation("व्हाट्सएप खोलो").contains("WhatsApp", ignoreCase = true))
        assertTrue(OnDeviceTranslator.fallbackRuleTranslation("গান চালাও").contains("music", ignoreCase = true))
    }

    @Test
    fun englishPassthroughWorksWithoutModification() = runBlocking {
        val result = OnDeviceTranslator.translateToEnglish("open YouTube and play music", "en-IN")
        assertEquals("open YouTube and play music", result)
    }

    @Test
    fun emptyOrBlankInputReturnsSame() = runBlocking {
        assertEquals("", OnDeviceTranslator.translateToEnglish("", "bn-IN"))
        assertEquals("   ", OnDeviceTranslator.translateToEnglish("   ", "hi-IN"))
    }
}
