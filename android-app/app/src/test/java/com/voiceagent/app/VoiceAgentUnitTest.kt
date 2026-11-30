package com.voiceagent.app

import com.google.gson.JsonParser
import com.voiceagent.app.accessibility.ActionExecutor
import com.voiceagent.app.accessibility.AgentAccessibilityService
import com.voiceagent.app.accessibility.NodeBounds
import com.voiceagent.app.accessibility.RawTreeNode
import com.voiceagent.app.accessibility.UiTreeParser
import com.voiceagent.app.locale.LocaleCatalog
import com.voiceagent.app.locale.LocaleManager
import com.voiceagent.app.network.AgentWebSocketClient
import com.voiceagent.app.network.CancelPayload
import com.voiceagent.app.network.ConfirmResponsePayload
import com.voiceagent.app.network.InstalledAppDto
import com.voiceagent.app.network.RegisterClientPayload
import com.voiceagent.app.network.ServerMessage
import com.voiceagent.app.network.SetLocalePayload
import com.voiceagent.app.network.UiSnapshotPayload
import com.voiceagent.app.network.VoiceCommandPayload
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class VoiceAgentUnitTest {

    private fun loadTranslationsJson(): String {
        val candidates = listOf(
            File("src/main/assets/translations.json"),
            File("app/src/main/assets/translations.json")
        )
        val file = candidates.firstOrNull { it.isFile }
            ?: error("Could not locate translations.json from ${File(".").absolutePath}")
        return file.readText(Charsets.UTF_8)
    }

    @Test
    fun translationsJson_hasAll23Locales_exactRtlFlags_andAll37Strings() {
        val expectedLocales = setOf(
            "en-IN", "as-IN", "bn-IN", "brx-IN", "doi-IN", "gu-IN", "hi-IN",
            "kn-IN", "kok-IN", "ks-IN", "mai-IN", "ml-IN", "mni-IN", "mr-IN",
            "ne-IN", "or-IN", "pa-IN", "sa-IN", "sat-IN", "sd-IN", "ta-IN",
            "te-IN", "ur-IN"
        )
        val expectedRtl = setOf("ks-IN", "sd-IN", "ur-IN")
        val expectedStringKeys = setOf(
            "app_title", "language_picker_title", "accessibility_disclosure",
            "accessibility_enabled", "accessibility_disabled", "grant_accessibility_btn",
            "server_url_label", "connect_btn", "disconnect_btn", "connected_label",
            "disconnected_label", "trigger_btn", "volume_up_hint", "listening_label",
            "working_label", "confirming_label", "done", "stopped", "confirm_btn",
            "cancel_btn", "stop_btn", "noise_rejected", "secure_screen",
            "connection_lost", "tts_unavailable_banner", "confirm_prompt_template",
            "disambiguate_template", "clarify_missing_detail", "working_opening",
            "working_tapping", "working_typing", "working_swiping",
            "error_app_not_found", "error_max_steps", "error_max_swipes",
            "error_invalid_node", "error_generic"
        )

        val catalog = LocaleCatalog.fromJson(loadTranslationsJson())
        assertEquals("en-IN", catalog.defaultLocale)
        assertEquals(23, catalog.locales.size)
        assertEquals(expectedLocales, catalog.locales.keys)

        for ((code, spec) in catalog.locales) {
            assertEquals(code, spec.code)
            assertTrue("englishName blank for $code", spec.englishName.isNotBlank())
            assertTrue("nativeName blank for $code", spec.nativeName.isNotBlank())
            assertTrue("speechLocale blank for $code", spec.speechLocale.isNotBlank())
            assertTrue("ttsLocale blank for $code", spec.ttsLocale.isNotBlank())
            assertTrue("greeting blank for $code", spec.greeting.isNotBlank())
            assertTrue("yesWords empty for $code", spec.yesWords.isNotEmpty())
            assertTrue("noWords empty for $code", spec.noWords.isNotEmpty())

            val shouldBeRtl = code in expectedRtl
            assertEquals("RTL mismatch for $code", shouldBeRtl, spec.rtl)
            assertEquals("isRtl helper mismatch for $code", shouldBeRtl, catalog.isRtl(code))

            assertEquals("String key mismatch for $code", expectedStringKeys, spec.strings.keys)
            for ((k, v) in spec.strings) {
                assertTrue("Blank string '$k' in $code", v.isNotBlank())
            }

            assertTrue(
                "confirm_prompt_template missing {target} in $code",
                spec.strings.getValue("confirm_prompt_template").contains("{target}")
            )
            assertTrue(
                "disambiguate_template missing {options} in $code",
                spec.strings.getValue("disambiguate_template").contains("{options}")
            )
            assertTrue(
                "working_opening missing {app} in $code",
                spec.strings.getValue("working_opening").contains("{app}")
            )
            assertTrue(
                "error_app_not_found missing {app} in $code",
                spec.strings.getValue("error_app_not_found").contains("{app}")
            )
        }

        val hi = catalog.getOrDefault("hi-IN")
        val formatted = hi.format("working_opening", "app" to "WhatsApp")
        assertTrue(formatted.contains("WhatsApp"))
        assertFalse(formatted.contains("{app}"))

        // Fallback on unknown locale never auto-detects and defaults to en-IN.
        assertEquals(LocaleManager.DEFAULT_LOCALE, catalog.getOrDefault("xx-UNKNOWN").code)
    }

    @Test
    fun uiTreeParser_respectsDepth30Cap_and40NodeCap() {
        // Build chain of depth 32; node at depth 30 is kept, depth 31 is dropped.
        var deepNode = RawTreeNode(
            text = "Depth31",
            clickable = true,
            bounds = NodeBounds(0, 0, 100, 40)
        )
        for (d in 30 downTo 1) {
            deepNode = RawTreeNode(
                text = if (d == 30) "Depth30" else null,
                clickable = d == 30,
                bounds = NodeBounds(0, 0, 100, 40),
                children = listOf(deepNode)
            )
        }
        val depthSnapshot = UiTreeParser.parseRawTree(
            RawTreeNode(children = listOf(deepNode)),
            packageName = "com.example.test"
        )
        assertFalse(depthSnapshot.secureScreen)
        assertEquals(1, depthSnapshot.nodes.size)
        assertEquals("Depth30", depthSnapshot.nodes.first().label)

        // Build 55 clickable children -> strictly capped at 40 with IDs 1..40.
        val manyChildren = (1..55).map { idx ->
            RawTreeNode(
                text = "Item $idx",
                clickable = true,
                bounds = NodeBounds(0, idx * 10, 200, idx * 10 + 40)
            )
        }
        val cappedSnapshot = UiTreeParser.parseRawTree(
            RawTreeNode(children = manyChildren),
            packageName = "com.example.list"
        )
        assertEquals(40, cappedSnapshot.nodes.size)
        assertEquals((1..40).toList(), cappedSnapshot.nodes.map { it.id })
        assertTrue(UiTreeParser.isValidNodeId(cappedSnapshot.nodeMap, 1))
        assertTrue(UiTreeParser.isValidNodeId(cappedSnapshot.nodeMap, 40))
        assertFalse(UiTreeParser.isValidNodeId(cappedSnapshot.nodeMap, 41))
        assertFalse(UiTreeParser.isValidNodeId(cappedSnapshot.nodeMap, null))
    }

    @Test
    fun uiTreeParser_labelPriority_toggleStates_andNoPixelsInDto() {
        val root = RawTreeNode(
            packageName = "com.whatsapp",
            children = listOf(
                RawTreeNode(
                    text = "Send",
                    contentDescription = "Send message",
                    viewIdResourceName = "com.whatsapp:id/send_btn",
                    clickable = true,
                    bounds = NodeBounds(900, 1800, 1040, 1920)
                ),
                RawTreeNode(
                    text = "",
                    contentDescription = "Attach media",
                    viewIdResourceName = "com.whatsapp:id/attach_btn",
                    clickable = true,
                    bounds = NodeBounds(760, 1800, 880, 1920)
                ),
                RawTreeNode(
                    clickable = true,
                    bounds = NodeBounds(0, 200, 1080, 340),
                    children = listOf(
                        RawTreeNode(text = "Rahul Sharma"),
                        RawTreeNode(text = "Hey there")
                    )
                ),
                RawTreeNode(
                    viewIdResourceName = "com.whatsapp:id/voice_note_fab",
                    clickable = true,
                    bounds = NodeBounds(920, 1600, 1050, 1730)
                ),
                RawTreeNode(
                    text = "Message",
                    clickable = true,
                    editable = true,
                    bounds = NodeBounds(120, 1800, 740, 1920)
                ),
                RawTreeNode(
                    text = "Wi-Fi",
                    clickable = true,
                    checkable = true,
                    checked = true,
                    bounds = NodeBounds(850, 400, 1020, 480)
                ),
                RawTreeNode(
                    text = "Bluetooth",
                    clickable = true,
                    checkable = true,
                    checked = false,
                    bounds = NodeBounds(850, 520, 1020, 600)
                )
            )
        )

        val snapshot = UiTreeParser.parseRawTree(root)
        assertFalse(snapshot.secureScreen)
        assertEquals(7, snapshot.nodes.size)

        assertEquals("Send", snapshot.nodes[0].label)
        assertEquals("Attach media", snapshot.nodes[1].label)
        assertEquals("Rahul Sharma · Hey there", snapshot.nodes[2].label)
        assertEquals("voice note fab", snapshot.nodes[3].label)

        assertEquals("input", snapshot.nodes[4].type)
        assertTrue(snapshot.nodes[4].editable)

        assertEquals("toggle", snapshot.nodes[5].type)
        assertEquals("on", snapshot.nodes[5].state)

        assertEquals("toggle", snapshot.nodes[6].type)
        assertEquals("off", snapshot.nodes[6].state)

        // Local map keeps exact pixel center coordinates for ActionExecutor.
        val sendCached = snapshot.nodeMap.getValue(1)
        assertEquals(970, sendCached.centerX)
        assertEquals(1860, sendCached.centerY)

        // Network UiNodeDto JSON must have strictly 6 fields and zero pixel coordinates.
        val json = AgentWebSocketClient.serializeClientEvent(
            UiSnapshotPayload(
                packageName = snapshot.packageName,
                secureScreen = snapshot.secureScreen,
                nodes = snapshot.nodes
            )
        )
        val nodesArray = JsonParser.parseString(json)
            .asJsonObject
            .getAsJsonArray("nodes")
        val firstNodeObj = nodesArray[0].asJsonObject
        val allowedKeys = setOf("id", "label", "type", "clickable", "editable", "state")
        assertTrue(firstNodeObj.keySet().all { it in allowedKeys })
        assertTrue(firstNodeObj.keySet().containsAll(setOf("id", "label", "type", "clickable", "editable")))
        val toggleNodeObj = nodesArray[5].asJsonObject
        assertEquals(allowedKeys, toggleNodeObj.keySet())
        assertEquals("on", toggleNodeObj.get("state").asString)
        assertFalse(firstNodeObj.has("cx"))
        assertFalse(firstNodeObj.has("cy"))
        assertFalse(firstNodeObj.has("centerX"))
        assertFalse(firstNodeObj.has("centerY"))
        assertFalse(firstNodeObj.has("bounds"))
        assertFalse(firstNodeObj.has("checkable"))
    }

    @Test
    fun uiTreeParser_flagSecureZeroNodes_haltsImmediately() {
        val emptySnapshot = UiTreeParser.parseRawTree(
            RawTreeNode(
                packageName = "com.bank.upi",
                children = listOf(
                    RawTreeNode(text = "Enter PIN", clickable = false, editable = false),
                    RawTreeNode(text = "Invisible", clickable = true, visibleToUser = false)
                )
            )
        )
        assertTrue(emptySnapshot.secureScreen)
        assertTrue(emptySnapshot.nodes.isEmpty())
        assertTrue(emptySnapshot.nodeMap.isEmpty())

        val nullSnapshot = UiTreeParser.parseRawTree(null, packageName = "com.bank.upi")
        assertTrue(nullSnapshot.secureScreen)
        assertTrue(nullSnapshot.nodes.isEmpty())
    }

    @Test
    fun webSocketProtocol_roundTripsAllEvents_andLockedConstantsMatch() {
        assertEquals(12, AgentAccessibilityService.MAX_TOTAL_STEPS_PER_COMMAND)
        assertEquals(5, AgentAccessibilityService.MAX_SWIPES_PER_STEP)
        assertEquals(450L, AgentAccessibilityService.VOLUME_HOLD_MS)
        assertEquals(500L, ActionExecutor.POST_ACTION_SETTLE_MS)
        assertEquals(300L, ActionExecutor.SWIPE_DURATION_MS)
        assertEquals(3000L, AgentWebSocketClient.TURN_TIMEOUT_MS)

        // Client -> Server serialization
        val regJson = AgentWebSocketClient.serializeClientEvent(
            RegisterClientPayload(
                locale = "hi-IN",
                deviceName = "Pixel 8",
                installedApps = listOf(InstalledAppDto("com.whatsapp", "WhatsApp"))
            )
        )
        val regObj = JsonParser.parseString(regJson).asJsonObject
        assertEquals("register_client", regObj.get("type").asString)
        assertEquals("android", regObj.get("client_type").asString)
        assertEquals("hi-IN", regObj.get("locale").asString)

        val locObj = JsonParser.parseString(
            AgentWebSocketClient.serializeClientEvent(SetLocalePayload(locale = "ur-IN"))
        ).asJsonObject
        assertEquals("set_locale", locObj.get("type").asString)
        assertEquals("ur-IN", locObj.get("locale").asString)

        val voiceObj = JsonParser.parseString(
            AgentWebSocketClient.serializeClientEvent(
                VoiceCommandPayload(text = "Open WhatsApp", confidence = 0.92f, durationMs = 1200L, locale = "en-IN")
            )
        ).asJsonObject
        assertEquals("voice_command", voiceObj.get("type").asString)
        assertEquals(1200L, voiceObj.get("duration_ms").asLong)

        val confirmObj = JsonParser.parseString(
            AgentWebSocketClient.serializeClientEvent(ConfirmResponsePayload(approved = true))
        ).asJsonObject
        assertEquals("confirm_response", confirmObj.get("type").asString)
        assertTrue(confirmObj.get("approved").asBoolean)

        val cancelObj = JsonParser.parseString(
            AgentWebSocketClient.serializeClientEvent(CancelPayload())
        ).asJsonObject
        assertEquals("cancel", cancelObj.get("type").asString)

        // Server -> Client parsing (all 7 event types)
        val stateMsg = AgentWebSocketClient.parseServerMessage(
            """{"type":"state_update","state":"PLANNING","message":"Planning","step_index":1,"total_steps":3}"""
        ) as ServerMessage.StateUpdate
        assertEquals("PLANNING", stateMsg.state)
        assertEquals(1, stateMsg.stepIndex)
        assertEquals(3, stateMsg.totalSteps)

        val clarifyMsg = AgentWebSocketClient.parseServerMessage(
            """{"type":"clarify_prompt","message":"Rahul Sharma or Rahul Verma?","options":["Rahul Sharma","Rahul Verma"]}"""
        ) as ServerMessage.ClarifyPrompt
        assertEquals(2, clarifyMsg.options?.size)

        val execMsg = AgentWebSocketClient.parseServerMessage(
            """{"type":"execute_action","action":"launch_package","id":null,"text":null,"package_name":"com.whatsapp","status_text":"Opening WhatsApp..."}"""
        ) as ServerMessage.ExecuteAction
        assertEquals("launch_package", execMsg.action)
        assertNull(execMsg.id)
        assertEquals("com.whatsapp", execMsg.packageName)

        val reqConfirm = AgentWebSocketClient.parseServerMessage(
            """{"type":"request_confirmation","action":"tap","id":4,"label":"Send","prompt":"Tap Send?","yes_words":["yes","haan"],"no_words":["no","nahi"]}"""
        ) as ServerMessage.RequestConfirmation
        assertEquals(4, reqConfirm.id)
        assertEquals(listOf("yes", "haan"), reqConfirm.yesWords)

        val speakMsg = AgentWebSocketClient.parseServerMessage(
            """{"type":"speak_and_show","message":"Opening Settings","state":"WORKING"}"""
        ) as ServerMessage.SpeakAndShow
        assertEquals("WORKING", speakMsg.state)

        val doneMsg = AgentWebSocketClient.parseServerMessage(
            """{"type":"done","message":"Done"}"""
        ) as ServerMessage.Done
        assertEquals("Done", doneMsg.message)

        val errMsg = AgentWebSocketClient.parseServerMessage(
            """{"type":"error","code":"secure_screen","message":"This screen is protected."}"""
        ) as ServerMessage.Error
        assertEquals("secure_screen", errMsg.code)
        assertNotNull(errMsg.message)
    }
}
