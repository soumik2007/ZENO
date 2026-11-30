package com.voiceagent.app.accessibility

import android.graphics.Rect
import android.os.Build
import android.view.accessibility.AccessibilityNodeInfo
import com.google.gson.annotations.SerializedName
import java.util.Collections
import java.util.IdentityHashMap

/**
 * Network DTO sent inside ui_snapshot.nodes.
 * Strictly 6 fields matching server/schemas.py UiNode (extra="forbid").
 * NEVER include pixel coordinates, centerX/centerY, or bounds here.
 */
data class UiNodeDto(
    @SerializedName("id") val id: Int,
    @SerializedName("label") val label: String,
    @SerializedName("type") val type: String,
    @SerializedName("clickable") val clickable: Boolean,
    @SerializedName("editable") val editable: Boolean,
    @SerializedName("state") val state: String?
)

data class NodeBounds(
    val left: Int,
    val top: Int,
    val right: Int,
    val bottom: Int
) {
    val width: Int get() = (right - left).coerceAtLeast(0)
    val height: Int get() = (bottom - top).coerceAtLeast(0)
    val centerX: Int get() = (left + right) / 2
    val centerY: Int get() = (top + bottom) / 2

    fun isNonEmpty(): Boolean = width > 0 && height > 0
}

/**
 * Local-only cached UI element containing pixel coordinates for ActionExecutor and FloatingPillManager.
 */
data class CachedNode(
    val id: Int,
    val label: String,
    val type: String,
    val clickable: Boolean,
    val editable: Boolean,
    val state: String?,
    val bounds: NodeBounds,
    val centerX: Int,
    val centerY: Int
)

data class ParsedUiSnapshot(
    val packageName: String?,
    val screenName: String?,
    val secureScreen: Boolean,
    val nodes: List<UiNodeDto>,
    val nodeMap: Map<Int, CachedNode>
)

/**
 * Pure Kotlin representation of a UI tree node so DFS traversal, label priority,
 * bounds filtering, caps, and FLAG_SECURE detection can be tested on JVM without Android framework mocks.
 */
data class RawTreeNode(
    val text: String? = null,
    val contentDescription: String? = null,
    val viewIdResourceName: String? = null,
    val className: String? = null,
    val packageName: String? = null,
    val clickable: Boolean = false,
    val editable: Boolean = false,
    val checkable: Boolean = false,
    val checked: Boolean = false,
    val visibleToUser: Boolean = true,
    val bounds: NodeBounds = NodeBounds(0, 0, 100, 48),
    val children: List<RawTreeNode> = emptyList()
)

object UiTreeParser {
    const val MAX_DEPTH = 30
    const val MAX_NODES = 40
    private const val MAX_DESCENDANT_LABEL_DEPTH = 3
    private const val MAX_DESCENDANT_SNIPPETS = 4

    internal fun isProtectedPackage(packageName: String?): Boolean {
        if (packageName.isNullOrBlank()) return false
        val low = packageName.lowercase()
        return low.contains("upi") || low.contains("bank") || low.contains("paisa") || low.contains("pin")
    }

    fun parseAccessibilityTree(
        root: AccessibilityNodeInfo?,
        packageNameOverride: String? = null,
        screenName: String? = null,
        forceSecure: Boolean = false
    ): ParsedUiSnapshot {
        val resolvedPkg = packageNameOverride ?: root?.packageName?.toString()
        if (forceSecure || root == null) {
            val isSecure = forceSecure || isProtectedPackage(resolvedPkg)
            return ParsedUiSnapshot(
                packageName = resolvedPkg,
                screenName = screenName,
                secureScreen = isSecure,
                nodes = emptyList(),
                nodeMap = emptyMap()
            )
        }
        val visited = Collections.newSetFromMap(IdentityHashMap<AccessibilityNodeInfo, Boolean>())
        val rawRoot = toRawTreeNode(root, depth = 0, visited = visited)
        return parseRawTree(
            root = rawRoot,
            packageName = resolvedPkg,
            screenName = screenName,
            forceSecure = forceSecure
        )
    }

    fun parseRawTree(
        root: RawTreeNode?,
        packageName: String? = null,
        screenName: String? = null,
        forceSecure: Boolean = false,
        maxDepth: Int = MAX_DEPTH,
        maxNodes: Int = MAX_NODES
    ): ParsedUiSnapshot {
        val resolvedPkg = packageName ?: root?.packageName
        if (forceSecure || root == null) {
            val isSecure = forceSecure || isProtectedPackage(resolvedPkg)
            return ParsedUiSnapshot(
                packageName = resolvedPkg,
                screenName = screenName,
                secureScreen = isSecure,
                nodes = emptyList(),
                nodeMap = emptyMap()
            )
        }

        val dtos = mutableListOf<UiNodeDto>()
        val cached = linkedMapOf<Int, CachedNode>()

        fun dfs(node: RawTreeNode, depth: Int) {
            if (depth > maxDepth || dtos.size >= maxNodes) return

            val isIconAction = !node.contentDescription.isNullOrBlank() && node.text.isNullOrBlank()
            val isInteractive = node.clickable || node.editable || node.checkable || isIconAction
            val isVisible = node.visibleToUser && (node.bounds.isNonEmpty() && node.bounds.right > 0 && node.bounds.bottom > 0)
            if (isInteractive && isVisible && node.bounds.isNonEmpty()) {
                val label = resolveLabel(node)
                val usableLabel = when {
                    label.isNotEmpty() -> label
                    node.editable -> "Input"
                    node.checkable -> "Toggle"
                    else -> ""
                }
                if (usableLabel.isNotEmpty()) {
                    val nextId = dtos.size + 1
                    val nodeType = when {
                        node.editable -> "input"
                        node.checkable -> "toggle"
                        else -> "button"
                    }
                    val nodeState = if (node.checkable) {
                        if (node.checked) "on" else "off"
                    } else {
                        null
                    }
                    dtos.add(
                        UiNodeDto(
                            id = nextId,
                            label = usableLabel,
                            type = nodeType,
                            clickable = node.clickable,
                            editable = node.editable,
                            state = nodeState
                        )
                    )
                    cached[nextId] = CachedNode(
                        id = nextId,
                        label = usableLabel,
                        type = nodeType,
                        clickable = node.clickable,
                        editable = node.editable,
                        state = nodeState,
                        bounds = node.bounds,
                        centerX = node.bounds.centerX,
                        centerY = node.bounds.centerY
                    )
                }
            }

            if (dtos.size >= maxNodes || depth >= maxDepth) return
            for (child in node.children) {
                if (dtos.size >= maxNodes) break
                dfs(child, depth + 1)
            }
        }

        dfs(root, 0)

        val isSecure = forceSecure || (dtos.isEmpty() && isProtectedPackage(resolvedPkg))
        return ParsedUiSnapshot(
            packageName = resolvedPkg,
            screenName = screenName,
            secureScreen = isSecure,
            nodes = dtos,
            nodeMap = cached
        )
    }

    fun isValidNodeId(nodeMap: Map<Int, CachedNode>, id: Int?): Boolean {
        return id != null && nodeMap.containsKey(id)
    }

    internal fun resolveLabel(node: RawTreeNode): String {
        val directText = node.text?.trim().orEmpty()
        if (directText.isNotEmpty()) return directText

        val contentDesc = node.contentDescription?.trim().orEmpty()
        if (contentDesc.isNotEmpty()) return contentDesc

        if (node.clickable || node.checkable) {
            val descendantText = collectShallowDescendantText(node)
            if (descendantText.isNotEmpty()) return descendantText
        }

        return cleanViewId(node.viewIdResourceName)
    }

    internal fun cleanViewId(viewIdResourceName: String?): String {
        val raw = viewIdResourceName?.trim().orEmpty()
        if (raw.isEmpty()) return ""
        val afterSlash = raw.substringAfter(":id/", raw).substringAfterLast('/')
        return afterSlash
            .replace('_', ' ')
            .replace('-', ' ')
            .replace(Regex("\\s+"), " ")
            .trim()
    }

    private fun collectShallowDescendantText(root: RawTreeNode): String {
        val snippets = mutableListOf<String>()

        fun walk(node: RawTreeNode, depth: Int) {
            if (depth > MAX_DESCENDANT_LABEL_DEPTH || snippets.size >= MAX_DESCENDANT_SNIPPETS) return
            for (child in node.children) {
                if (snippets.size >= MAX_DESCENDANT_SNIPPETS) break
                val t = child.text?.trim().orEmpty()
                val d = child.contentDescription?.trim().orEmpty()
                val candidate = t.ifEmpty { d }
                if (candidate.isNotEmpty() && !snippets.contains(candidate)) {
                    snippets.add(candidate)
                }
                walk(child, depth + 1)
            }
        }

        walk(root, 1)
        return snippets.joinToString(" · ")
    }

    @Suppress("DEPRECATION")
    private fun toRawTreeNode(
        node: AccessibilityNodeInfo,
        depth: Int,
        visited: MutableSet<AccessibilityNodeInfo>
    ): RawTreeNode? {
        if (depth > MAX_DEPTH || !visited.add(node)) return null

        val rect = Rect()
        node.getBoundsInScreen(rect)
        val childCount = node.childCount
        val children = if (depth < MAX_DEPTH && childCount > 0) {
            ArrayList<RawTreeNode>(childCount).apply {
                for (i in 0 until childCount) {
                    val child = node.getChild(i) ?: continue
                    toRawTreeNode(child, depth + 1, visited)?.let { add(it) }
                }
            }
        } else {
            emptyList()
        }

        val hasClick = node.isClickable || node.actionList.any {
            it.id == AccessibilityNodeInfo.ACTION_CLICK ||
            (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP && it == AccessibilityNodeInfo.AccessibilityAction.ACTION_CLICK)
        }
        val hasSetText = node.actionList.any {
            it.id == AccessibilityNodeInfo.ACTION_SET_TEXT ||
            (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP && it == AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT)
        }
        val isEditClass = node.className?.let {
            it.contains("EditText", ignoreCase = true) ||
            it.contains("AutoCompleteTextView", ignoreCase = true) ||
            it.contains("SearchAutoComplete", ignoreCase = true)
        } == true
        val isButtonClass = node.className?.let {
            it.contains("Button", ignoreCase = true) || it.contains("ActionMenuItemView", ignoreCase = true)
        } == true

        return RawTreeNode(
            text = node.text?.toString(),
            contentDescription = node.contentDescription?.toString(),
            viewIdResourceName = node.viewIdResourceName,
            className = node.className?.toString(),
            packageName = node.packageName?.toString(),
            clickable = hasClick || isButtonClass || isEditClass,
            editable = node.isEditable || hasSetText || isEditClass,
            checkable = node.isCheckable,
            checked = node.isChecked,
            visibleToUser = node.isVisibleToUser,
            bounds = NodeBounds(rect.left, rect.top, rect.right, rect.bottom),
            children = children
        )
    }
}
