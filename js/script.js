function generateHighResIconMeta(urlString) {
    try {
        const urlObj = typeof urlString === 'string' ? new URL(urlString) : urlString;
        const origin = urlObj.origin;
        // Return the first high-quality candidate; fallbacks are no longer stored.
        return { icon: `${origin}/apple-touch-icon.png` };
    } catch (error) {
        return { icon: 'icons/default.svg' };
    }
}

function createDefaultBookmark(id, title, url) {
    const iconMeta = generateHighResIconMeta(url);
    return {
        id,
        title,
        url,
        iconType: 'favicon',
        icon: iconMeta.icon
    };
}

const LOCAL_ONLY_MODE = true;

const STORAGE_MODES = {
    BROWSER: 'browser'
};

const STORAGE_KEYS = {
    DATA: 'MyLocalNewTabData',
    SETTINGS: 'MyLocalNewTabSettings',
    // 兼容历史版本：旧版本可能把背景图拆分到单独 key 中
    BACKGROUND_IMAGE: 'MyLocalNewTabBgImage'
};

const DEFAULT_BACKGROUND = {
    image: '',
    source: '',
    opacity: 0.7
};

const DEFAULT_SETTINGS = {
    storageMode: STORAGE_MODES.BROWSER,
    searchEngine: 'google',
    background: JSON.parse(JSON.stringify(DEFAULT_BACKGROUND)),
    uiOpacity: 1,
    customDomain: ''
};

const DEFAULT_SWATCH_COLOR = '#4ac55c';
const NETWORK_FETCH_TIMEOUT = 15000;

const IMPORT_SOURCES = {
    EDGE_TAB: 'MyLocalNewTab',
    WETAB: 'wetab',
    EDGE_BOOKMARK: 'edge_bookmark',
    SAFARI_BOOKMARK: 'safari_bookmark'
};

const IMPORT_MODES = {
    MERGE: 'merge',
    OVERWRITE: 'overwrite'
};

const MAX_CACHED_ICON_BYTES = 500 * 1024;
const DEFAULT_EXTERNAL_FETCH_MAX_BYTES = 30 * 1024 * 1024;
const DEFAULT_EXTERNAL_TEXT_FETCH_MAX_BYTES = 1024 * 1024;
const LOCAL_ASSET_PATH_PATTERN = /^\/assets\/[0-9a-f]{32}(?:\.[a-z0-9]{1,8})?$/i;
const api = window.webnavApi;
const BITMAP_TYPES = new Set(['image/png', 'image/jpeg', 'image/jpg', 'image/webp', 'image/gif',
    'image/bmp', 'image/x-icon', 'image/vnd.microsoft.icon', 'image/ico', 'image/icon', 'image/avif',
    'image/svg+xml']);

function isBitmapMime(type) {
    return typeof type === 'string' && BITMAP_TYPES.has(type.split(';')[0].trim().toLowerCase());
}

function isBitmapDataUrl(value) {
    if (typeof value !== 'string' || !/^data:/i.test(value)) return false;
    const comma = value.indexOf(',');
    return comma > 5 && comma < value.length - 1 && isBitmapMime(value.slice(5, comma));
}

function httpUrl(value, base) {
    if (typeof value !== 'string' || !value.trim() || /[\x00-\x1f\\]/.test(value)) return null;
    try {
        const url = new URL(value, base);
        return /^https?:$/.test(url.protocol) && url.hostname && !url.username && !url.password ? url : null;
    } catch (_) {
        return null;
    }
}

function safeImageUrl(value) {
    if (typeof value !== 'string') return '';
    const image = value.trim();
    if (isBitmapDataUrl(image) || isPersistedAssetPath(image)) return image;
    const url = httpUrl(image);
    if (!url) return '';
    return isPersistedAssetPath(url.pathname) ? url.pathname + url.search : url.href;
}

function cssImageUrl(value) {
    return `url("${value.replace(/["\\\n\r\f]/g, char => '\\' + char.charCodeAt(0).toString(16) + ' ')}")`;
}

/**
 * 获取 API 基础 URL。
 * 如果设置了自定义域名则使用该域名，否则返回空字符串（使用当前 origin）。
 */
function getApiBaseUrl() {
    return api.getBaseUrl();
}

/**
 * 将 /assets/ 相对路径解析为完整 URL（用于资源展示）。
 * 仅当设置了自定义域名且路径是本地资源路径时才拼接。
 */
function resolveAssetDisplayUrl(path) {
    return isPersistedAssetPath(path) ? getApiBaseUrl() + path : path;
}

function clamp01(value, fallback = 0) {
    const num = typeof value === 'string' ? parseFloat(value) : value;
    if (!Number.isFinite(num)) return fallback;
    if (num > 1) return 1;
    if (num < 0) return 0;
    return num;
}

function isPersistedAssetPath(path = '') {
    if (!path || typeof path !== 'string') return false;
    const plainPath = path.split('?')[0].split('#')[0];
    return LOCAL_ASSET_PATH_PATTERN.test(plainPath);
}

function normalizeBackgroundSettings(raw = {}) {
    const merged = { ...DEFAULT_BACKGROUND, ...(raw || {}) };
    const image = safeImageUrl(merged.image);
    const source = httpUrl(merged.source || merged.sourceUrl)?.href;
    return {
        image,
        source: source || (image.startsWith('http') ? image : ''),
        opacity: clamp01(merged.opacity, DEFAULT_BACKGROUND.opacity)
    };
}

function normalizeUiOpacity(value) {
    return clamp01(value ?? DEFAULT_SETTINGS.uiOpacity, DEFAULT_SETTINGS.uiOpacity);
}

function getUiOpacity(value = appSettings.uiOpacity) {
    return normalizeUiOpacity(value);
}

function applyUiOpacity(value = appSettings.uiOpacity) {
    const opacity = normalizeUiOpacity(value);
    appSettings.uiOpacity = opacity;
    const root = document.documentElement;
    if (root) {
        root.style.setProperty('--ui-opacity', opacity);
    }
    return opacity;
}

function mergeSettingsWithDefaults(raw = {}) {
    const base = raw && typeof raw === 'object' ? raw : {};
    return {
        ...DEFAULT_SETTINGS,
        searchEngine: ['google', 'bing', 'baidu', 'yahoo'].includes(base.searchEngine)
            ? base.searchEngine : DEFAULT_SETTINGS.searchEngine,
        uiOpacity: normalizeUiOpacity(base.uiOpacity),
        background: normalizeBackgroundSettings(base.background),
        customDomain: getApiBaseUrl()
    };
}

// 默认数据
// 优化深拷贝函数
function deepClone(obj) {
    if (typeof structuredClone === 'function') {
        try {
            return structuredClone(obj);
        } catch (e) {
            // 某些对象无法被 structuredClone，回退到 JSON 方式
        }
    }
    return JSON.parse(JSON.stringify(obj));
}

const DEFAULT_DATA = {
    categories: [
        { 
            id: 'cat_default', 
            name: '常用', 
            bookmarks: [
                createDefaultBookmark('bm_1', 'Google', 'https://www.google.com'),
                createDefaultBookmark('bm_2', 'Bilibili', 'https://www.bilibili.com'),
                createDefaultBookmark('bm_3', 'GitHub', 'https://github.com')
            ] 
        }
    ],
    activeCategory: 'cat_default',
    background: normalizeBackgroundSettings(DEFAULT_BACKGROUND),
    uiOpacity: DEFAULT_SETTINGS.uiOpacity
};

let appData = deepClone(DEFAULT_DATA);
let appSettings = { ...DEFAULT_SETTINGS };
let autoIconCandidates = [];
let selectedAutoIcon = null;
let selectedCustomIconSrc = '';
let customIconMode = 'upload';
let pendingAutoIconSelectionSrc = null;
let lastAutoIconUrl = '';
let isFetchingAutoIcons = false;
const DRAG_LONG_PRESS_MS = 90; // 调优为 90ms，提供更灵敏的选中体验
const TOUCH_LONGPRESS_MS = 500; // 触屏长按阈值（弹出操作菜单）
let isFormSubmitting = false; // 表单提交锁，防止重复提交
const dragState = {
    timerId: null,
    draggingId: null,
    sourceCategoryId: null,
    sourceFolderId: null,
    placeholder: null,
    activeContainer: null,
    hoverTargetId: null,
    hoverStartTs: 0,
    mergeIntent: false,
    dropHandled: false,
    lastPlaceholderTargetId: null,
    lastPlaceholderBefore: null,
    lastPlaceholderContainer: null,
    lastPlaceholderMoveTs: 0,
    mergeLockTargetId: null,
    mergeLockUntil: 0,
    lastPosition: { x: 0, y: 0 }
};
const categoryDragState = {
    timerId: null,
    draggingId: null,
    placeholder: null,
    dropHandled: false
};
const modalState = {
    editingId: null,
    originalFields: null,
    type: 'link',
    originCategoryId: null,
    originFolderId: null,
    originIndex: -1,
    targetCategoryId: null,
    targetFolderId: null,
    lockType: false
};
let openFolderId = null;
let openFolderCategoryId = null;
const modalAnimations = new WeakMap();
const modalAnchors = new WeakMap();
let folderAnchorSnapshot = {
    folderId: null,
    rect: null,
    element: null
};

// 批量选择相关状态
const batchSelectState = {
    enabled: false,
    selectedIds: new Set(),
    categoryId: null,
    folderId: null
};

// ======================== Toast 通知 ========================
let _toastTimer = null;
function showToast(message, duration = 3000) {
    let toast = document.getElementById('webnav-toast');
    if (!toast) {
        toast = document.createElement('div');
        toast.id = 'webnav-toast';
        toast.className = 'webnav-toast';
        document.body.appendChild(toast);
    }
    toast.textContent = message;
    toast.classList.add('visible');
    if (_toastTimer) clearTimeout(_toastTimer);
    if (duration > 0) {
        _toastTimer = setTimeout(() => {
            toast.classList.remove('visible');
            _toastTimer = null;
        }, duration);
    }
}

// ======================== 自定义确认弹窗 ========================
let dismissConfirm = null;
function showConfirmDialog(message, { title = '确认', confirmText = '确定', cancelText = '取消', danger = false } = {}) {
    return new Promise((resolve) => {
        dismissConfirm?.(false);
        document.getElementById('customConfirmOverlay')?.remove();
        const generation = sessionGeneration;

        const overlay = document.createElement('div');
        overlay.id = 'customConfirmOverlay';
        overlay.className = 'confirm-overlay';

        const dialog = document.createElement('div');
        dialog.className = 'confirm-dialog';

        const titleEl = document.createElement('div');
        titleEl.className = 'confirm-title';
        titleEl.textContent = title;

        const msgEl = document.createElement('div');
        msgEl.className = 'confirm-message';
        msgEl.textContent = message;

        const actions = document.createElement('div');
        actions.className = 'confirm-actions';

        const cancelBtn = document.createElement('button');
        cancelBtn.className = 'btn-secondary';
        cancelBtn.textContent = cancelText;

        const confirmBtn = document.createElement('button');
        confirmBtn.className = danger ? 'btn-primary btn-danger' : 'btn-primary';
        confirmBtn.textContent = confirmText;

        const handler = (event) => {
            if (event.key !== 'Escape' && event.key !== 'Enter') return;
            event.stopPropagation();
            event.preventDefault();
            cleanup(event.key === 'Enter' && document.activeElement === confirmBtn);
        };
        const cleanup = (result) => {
            if (dismissConfirm !== cleanup) return;
            dismissConfirm = null;
            document.removeEventListener('keydown', handler);
            overlay.classList.add('closing');
            dialog.classList.add('closing');
            const onEnd = () => {
                clearTimeout(timer);
                overlay.remove();
                resolve(result && generation === sessionGeneration && !importing);
            };
            overlay.addEventListener('animationend', onEnd, { once: true });
            const timer = setTimeout(onEnd, 250);
        };

        dismissConfirm = cleanup;
        cancelBtn.onclick = () => cleanup(false);
        confirmBtn.onclick = () => cleanup(true);
        overlay.addEventListener('pointerdown', (e) => {
            if (e.target === overlay) cleanup(false);
        });
        document.addEventListener('keydown', handler);

        actions.appendChild(cancelBtn);
        actions.appendChild(confirmBtn);
        dialog.appendChild(titleEl);
        dialog.appendChild(msgEl);
        dialog.appendChild(actions);
        overlay.appendChild(dialog);
        document.body.appendChild(overlay);

        // 自动聚焦确认按钮
        requestAnimationFrame(() => confirmBtn.focus());
    });
}

function syncThemeWithSystem() {
    if (!window.matchMedia) return;
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const applyTheme = () => {
        document.documentElement.dataset.theme = media.matches ? 'dark' : 'light';
    };
    applyTheme();
    if (typeof media.addEventListener === 'function') {
        media.addEventListener('change', applyTheme);
    } else if (typeof media.addListener === 'function') {
        media.addListener(applyTheme);
    }
}

function escapeForSelector(value) {
    if (window.CSS && typeof CSS.escape === 'function') {
        return CSS.escape(value);
    }
    return value ? value.replace(/[^a-zA-Z0-9_-]/g, '\\$&') : '';
}

function findBookmarkCardElement(bookmarkId) {
    if (!bookmarkId) return null;
    try {
        const safeId = escapeForSelector(bookmarkId);
        return document.querySelector(`.bookmark-card[data-id="${safeId}"]`);
    } catch (error) {
        return null;
    }
}

function walkBookmarkNode(node, visitor) {
    if (!node) return;
    visitor(node);
    if (node.type === 'folder' && Array.isArray(node.children)) {
        node.children.forEach(child => walkBookmarkNode(child, visitor));
    }
}

function walkCategoryBookmarks(category, visitor) {
    if (!category || !Array.isArray(category.bookmarks)) return;
    category.bookmarks.forEach(bm => walkBookmarkNode(bm, visitor));
}

function normalizeFolderChildTitles(folderTitle, children, { clone = false } = {}) {
    if (!Array.isArray(children)) {
        return clone ? [] : false;
    }
    const prefix = folderTitle ? `${folderTitle} / ` : '';
    let changed = false;
    const target = clone ? children.map(child => child ? { ...child } : child) : children;
    if (prefix) {
        target.forEach(child => {
            if (!child || !child.title) return;
            if (child.title.startsWith(prefix)) {
                child.title = child.title.slice(prefix.length);
                changed = true;
            }
        });
    }
    return clone ? target : changed;
}

function measureOverlapRect(rectA, rectB) {
    const x1 = Math.max(rectA.left, rectB.left);
    const y1 = Math.max(rectA.top, rectB.top);
    const x2 = Math.min(rectA.right, rectB.right);
    const y2 = Math.min(rectA.bottom, rectB.bottom);
    const width = Math.max(0, x2 - x1);
    const height = Math.max(0, y2 - y1);
    return { width, height, area: width * height };
}

function shrinkRect(rect, ratio = 0.7) {
    const w = rect.width * ratio;
    const h = rect.height * ratio;
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    return {
        left: cx - w / 2,
        right: cx + w / 2,
        top: cy - h / 2,
        bottom: cy + h / 2,
        width: w,
        height: h
    };
}

function isPointInsideRect(point, rect) {
    return point.x >= rect.left && point.x <= rect.right && point.y >= rect.top && point.y <= rect.bottom;
}

function getCategoryById(categoryId) {
    if (!appData || !Array.isArray(appData.categories)) return null;
    return appData.categories.find(cat => cat.id === categoryId);
}

function getActiveCategory() {
    return getCategoryById(appData.activeCategory);
}

function findBookmarkLocation(bookmarkId, data = appData) {
    if (!bookmarkId || !data || !Array.isArray(data.categories)) return null;
    for (const cat of data.categories) {
        const result = findInList(cat.bookmarks, bookmarkId, null);
        if (result) {
            return { ...result, category: cat, categoryId: cat.id };
        }
    }
    return null;

    function findInList(list, id, parentFolder) {
        if (!Array.isArray(list)) return null;
        for (let i = 0; i < list.length; i++) {
            const item = list[i];
            if (!item) continue;
            if (item.id === id) {
                return {
                    bookmark: item,
                    index: i,
                    listRef: list,
                    parentFolder,
                    parentFolderId: parentFolder ? parentFolder.id : null
                };
            }
            if (item.type === 'folder') {
                const nested = findInList(item.children, id, item);
                if (nested) return nested;
            }
        }
        return null;
    }
}

function getFolderDepth(folderId) {
    if (!folderId) return 0;
    let depth = 1;
    let loc = findBookmarkLocation(folderId);
    while (loc && loc.parentFolderId) {
        depth++;
        loc = findBookmarkLocation(loc.parentFolderId);
    }
    return depth;
}

function folderHeight(bookmark) {
    if (bookmark.type !== 'folder') return 0;
    return 1 + (bookmark.children || []).reduce((height, child) => Math.max(height, folderHeight(child)), 0);
}

function canPlaceBookmark(bookmark, folderId, extraDepth = 0) {
    return !!bookmark && (!folderId || !isDescendant(bookmark.id, folderId)) &&
        getFolderDepth(folderId) + extraDepth + folderHeight(bookmark) <= 3;
}

function getBookmarkList(categoryId, folderId = null) {
    const cat = getCategoryById(categoryId);
    if (!cat) return null;
    if (!folderId) return cat.bookmarks;
    const folderLoc = findBookmarkLocation(folderId);
    if (folderLoc && folderLoc.categoryId === categoryId && folderLoc.bookmark.type === 'folder') {
        folderLoc.bookmark.children = Array.isArray(folderLoc.bookmark.children) ? folderLoc.bookmark.children : [];
        return folderLoc.bookmark.children;
    }
    return null;
}

function removeBookmarkAtLocation(location) {
    if (!location || !Array.isArray(location.listRef)) return null;
    const idx = location.listRef.findIndex(item => item && item.id === location.bookmark.id);
    if (idx === -1) return null;
    const [removed] = location.listRef.splice(idx, 1);
    return removed;
}

function removeBookmarkById(bookmarkId) {
    const loc = findBookmarkLocation(bookmarkId);
    if (!loc) return null;
    const removed = removeBookmarkAtLocation(loc);
    if (!removed) return null;
    return {
        bookmark: removed,
        categoryId: loc.categoryId,
        parentFolderId: loc.parentFolderId
    };
}

function checkAndRemoveEmptyFolder(folderId, categoryId) {
    if (!folderId) return;
    const folderLoc = findBookmarkLocation(folderId);
    if (!folderLoc || folderLoc.bookmark.type !== 'folder') return;
    
    const list = folderLoc.bookmark.children;
    if (!Array.isArray(list)) return;

    if (list.length === 0) {
        removeBookmarkById(folderId);
        if (openFolderId === folderId) {
            closeFolderModal();
        }
    } else if (list.length === 1) {
        const remainingBookmark = list[0];
        // 保留仅包含子文件夹的层级，避免拖入子文件夹后父级被解散导致视图闪退
        if (remainingBookmark && remainingBookmark.type === 'folder') {
            return;
        }
        // 文件夹仅剩一个图标时，自动解散文件夹
        if (folderLoc && Array.isArray(folderLoc.listRef)) {
            // 移除文件夹
            folderLoc.listRef.splice(folderLoc.index, 1);
            // 将剩余图标插入到原文件夹位置
            folderLoc.listRef.splice(folderLoc.index, 0, remainingBookmark);
            
            if (openFolderId === folderId) {
                closeFolderModal();
            }
        }
    }
}

function insertBookmarkToList(list, index, bookmark) {
    if (!Array.isArray(list) || !bookmark) return false;
    const safeIndex = Math.max(0, Math.min(index ?? list.length, list.length));
    list.splice(safeIndex, 0, bookmark);
    return true;
}

function moveBookmarkTo(bookmarkId, targetCategoryId, targetFolderId = null, targetIndex = null) {
    const targetList = getBookmarkList(targetCategoryId, targetFolderId);
    const source = findBookmarkLocation(bookmarkId);
    if (!targetList || !canPlaceBookmark(source?.bookmark, targetFolderId)) return false;
    const removed = removeBookmarkById(bookmarkId);
    if (!removed) return false;
    const insertIndex = targetIndex === null || targetIndex === undefined ? targetList.length : targetIndex;
    insertBookmarkToList(targetList, insertIndex, removed.bookmark);
    
    if (removed.parentFolderId && (removed.parentFolderId !== targetFolderId || removed.categoryId !== targetCategoryId)) {
        checkAndRemoveEmptyFolder(removed.parentFolderId, removed.categoryId);
    }

    // 拖拽操作完成后立即保存，避免用户快速切换标签页时数据丢失
    saveData({ immediate: true });
    // 拖拽操作统一跳过全局刷新动画，仅在同列表时尝试 DOM 重用
    const isSameList = removed.categoryId === targetCategoryId && removed.parentFolderId === targetFolderId;
    
    const updateDOM = () => {
        renderApp({ skipAnimation: true, reorder: isSameList });
        refreshOpenFolderView({ skipAnimation: true, reorder: isSameList });
    };

    if (document.startViewTransition) {
        document.startViewTransition(updateDOM);
    } else {
        updateDOM();
    }
    
    return true;
}

let pendingStorageMode = STORAGE_MODES.BROWSER;
let pointerDownOutsideModal = false;
let pointerDownOnContextMenu = false;
const MOBILE_LAYOUT_BREAKPOINT = 768;
let isMobileSidebarOpen = false;
let responsiveLayoutFrame = null;

// DOM 元素
const els = {
    header: document.querySelector('header'),
    sidebar: document.getElementById('sidebarNav'),
    sidebarToggleBtn: document.getElementById('sidebarToggleBtn'),
    sidebarBackdrop: document.getElementById('sidebarBackdrop'),
    searchInput: document.getElementById('searchInput'),
    searchForm: document.getElementById('searchForm'),
    searchEngineSelect: document.getElementById('searchEngineSelect'),
    categoryList: document.getElementById('categoryList'),
    addCategoryBtn: document.getElementById('addCategoryBtn'),
    bookmarkGrid: document.getElementById('bookmarkGrid'),
    
    // Modals
    bookmarkModal: document.getElementById('bookmarkModal'),
    categoryModal: document.getElementById('categoryModal'),
    settingsModal: document.getElementById('settingsModal'),
    
    // Forms
    bookmarkForm: document.getElementById('bookmarkForm'),
    categoryForm: document.getElementById('categoryForm'),
    
    // Form Inputs
    bookmarkTypeSwitch: document.getElementById('bookmarkTypeSwitch'),
    bookmarkTypeButtons: document.querySelectorAll('#bookmarkTypeSwitch .type-chip'),
    typeSections: document.querySelectorAll('.type-section'),
    bookmarkUrl: document.getElementById('bookmarkUrl'),
    bookmarkTitle: document.getElementById('bookmarkTitle'),
    bookmarkCategory: document.getElementById('bookmarkCategory'),
    categoryFormGroup: document.getElementById('categoryFormGroup'),
    iconPreview: document.getElementById('iconPreview'),
    customIconInput: document.getElementById('customIconInput'),
    customIconControls: document.getElementById('customIconControls'),
    customIconTabs: document.querySelectorAll('.custom-icon-tab'),
    customIconPanels: document.querySelectorAll('.custom-icon-panel'),
    swatchColor: document.getElementById('swatchColor'),
    swatchText: document.getElementById('swatchText'),
    swatchApplyBtn: document.getElementById('swatchApplyBtn'),
    toggleBgSettingsBtn: document.getElementById('toggleBgSettingsBtn'),
    bgSettingsPanel: document.getElementById('bgSettingsPanel'),
    bgLocalSection: document.getElementById('bgLocalSection'),
    bgModeTabs: document.querySelectorAll('.bg-mode-tab'),
    bgModePanels: document.querySelectorAll('.bg-mode-panel'),
    bgStatusTag: document.getElementById('bgStatusTag'),
    bgSourceTip: document.getElementById('bgSourceTip'),
    backgroundImageInput: document.getElementById('backgroundImageInput'),
    backgroundUrlInput: document.getElementById('backgroundUrlInput'),
    backgroundOpacity: document.getElementById('backgroundOpacity'),
    backgroundOpacityValue: document.getElementById('backgroundOpacityValue'),
    uiOpacity: document.getElementById('uiOpacity'),
    uiOpacityValue: document.getElementById('uiOpacityValue'),
    backgroundPreview: document.getElementById('backgroundPreview'),
    folderModal: document.getElementById('folderModal'),
    folderModalTitle: document.getElementById('folderModalTitle'),
    folderContent: document.getElementById('folderContent'),
    closeFolderBtn: document.getElementById('closeFolderBtn'),
    autoIconResults: document.getElementById('autoIconResults'),
    iconResultsGrid: document.getElementById('iconResultsGrid'),
    refreshIconsBtn: document.getElementById('refreshIconsBtn'),
    autoIconControls: document.getElementById('autoIconControls'),
    categoryName: document.getElementById('categoryName'),
    modalTitle: document.getElementById('modalTitle'),
    
    // Buttons
    cancelBookmarkBtn: document.getElementById('cancelBookmarkBtn'),
    cancelCategoryBtn: document.getElementById('cancelCategoryBtn'),
    settingsBtn: document.getElementById('settingsBtn'),
    closeSettingsBtn: document.getElementById('closeSettingsBtn'),
    applySettingsBtn: document.getElementById('applySettingsBtn'),
    exportDataBtn: document.getElementById('exportDataBtn'),
    clearBackgroundBtn: document.getElementById('clearBackgroundBtn'),
    
    // Radio
    iconTypeRadios: document.getElementsByName('iconType'),
    storageModeRadios: document.getElementsByName('storageMode'),

    // Inputs
    importDataInput: document.getElementById('importDataInput'),
    importSourceSelect: document.getElementById('importSource'),
    importModeSelect: document.getElementById('importMode'),

    // Info blocks
    browserStorageInfo: document.getElementById('browserStorageInfo'),

    // 自定义域名
    customDomainInput: document.getElementById('customDomainInput'),
    
    // 书签搜索
    bookmarkSearchInput: document.getElementById('bookmarkSearchInput'),
    clearBookmarkSearch: document.getElementById('clearBookmarkSearch'),
    searchResultsPanel: document.getElementById('searchResultsPanel'),
    searchResultsGrid: document.getElementById('searchResultsGrid'),
    searchResultsCount: document.getElementById('searchResultsCount'),

    // 图标缓存诊断
    iconCacheStatusText: document.getElementById('iconCacheStatusText'),
    retryUncachedIconsBtn: document.getElementById('retryUncachedIconsBtn'),
    uncachedIconList: document.getElementById('uncachedIconList'),

    // 认证相关
    loginOverlay: document.getElementById('loginOverlay'),
    loginForm: document.getElementById('loginForm'),
    loginUsername: document.getElementById('loginUsername'),
    loginPassword: document.getElementById('loginPassword'),
    loginError: document.getElementById('loginError'),
    userMenuBtn: document.getElementById('userMenuBtn'),
    userMenuPopup: document.getElementById('userMenuPopup'),
    userMenuName: document.getElementById('userMenuName'),
    userMenuRole: document.getElementById('userMenuRole'),
    userProfileBtn: document.getElementById('userProfileBtn'),
    userLogoutBtn: document.getElementById('userLogoutBtn'),
    profileModal: document.getElementById('profileModal'),
    profileForm: document.getElementById('profileForm'),
    profileUsername: document.getElementById('profileUsername'),
    profileCurrentPassword: document.getElementById('profileCurrentPassword'),
    profilePassword: document.getElementById('profilePassword'),
    profilePasswordConfirm: document.getElementById('profilePasswordConfirm'),
    profileInvalidateSessions: document.getElementById('profileInvalidateSessions'),
    profileError: document.getElementById('profileError'),
    profileSuccess: document.getElementById('profileSuccess'),
    cancelProfileBtn: document.getElementById('cancelProfileBtn'),

    // 首次设置相关
    setupOverlay: document.getElementById('setupOverlay'),
    setupForm: document.getElementById('setupForm'),
    setupFormView: document.getElementById('setupFormView'),
    setupTokenView: document.getElementById('setupTokenView'),
    setupUsername: document.getElementById('setupUsername'),
    setupPassword: document.getElementById('setupPassword'),
    setupPasswordConfirm: document.getElementById('setupPasswordConfirm'),
    setupError: document.getElementById('setupError'),
    setupSubmitBtn: document.getElementById('setupSubmitBtn'),
    setupTokenValue: document.getElementById('setupTokenValue'),
    setupCopyTokenBtn: document.getElementById('setupCopyTokenBtn'),
    setupContinueBtn: document.getElementById('setupContinueBtn')
};

// ---- 认证状态 ----
let currentUser = null; // { id, username, original_username, role }
Object.defineProperty(api, 'userId', { get: () => currentUser?.id });
let sessionGeneration = 0;
const VALID_USERNAME = /^[A-Za-z0-9_\-\u4e00-\u9fff.]{1,64}$/;

function validPassword(password) {
    return Array.from(password).length >= 8 && /\S/.test(password);
}

function getCsrfToken() {
    return api.getCsrfToken();
}

async function authFetch(url, options = {}) {
    return api.request(url, options, getCsrfToken());
}

async function checkAuth() {
    try {
        const resp = await authFetch('/api/auth/me');
        if (!resp.ok) return null;
        const data = await resp.json();
        if (data.ok && data.user) {
            api.setCsrfToken(data.csrfToken);
            return data.user;
        }
    } catch (_) {}
    return null;
}

function showLoginOverlay() {
    if (els.loginOverlay) els.loginOverlay.classList.remove('hidden');
    if (els.loginUsername) els.loginUsername.focus();
}

function hideLoginOverlay() {
    if (els.loginOverlay) els.loginOverlay.classList.add('hidden');
    if (els.loginError) els.loginError.classList.add('hidden');
    if (els.loginForm) els.loginForm.reset();
}

function updateUserUI(user) {
    currentUser = user;
    if (user) {
        if (els.userMenuBtn) els.userMenuBtn.classList.add('logged-in');
        if (els.userMenuName) els.userMenuName.textContent = user.username;
        if (els.userMenuRole) {
            els.userMenuRole.textContent = user.role === 'admin' ? '管理员' : '普通用户';
            els.userMenuRole.className = 'user-menu-role role-' + user.role;
        }
    } else {
        if (els.userMenuBtn) els.userMenuBtn.classList.remove('logged-in');
        if (els.userMenuName) els.userMenuName.textContent = '';
        if (els.userMenuRole) els.userMenuRole.textContent = '';
    }
}

async function handleLogin(e) {
    e.preventDefault();
    const username = (els.loginUsername?.value || '').trim();
    const password = els.loginPassword?.value || '';
    if (!username || !password) {
        showLoginError('请输入用户名和密码');
        return;
    }
    const generation = sessionGeneration;
    try {
        const resp = await authFetch('/api/auth/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password })
        });
        const data = await resp.json();
        if (generation !== sessionGeneration) return;
        if (!resp.ok || !data.ok) {
            showLoginError(data.error || '登录失败');
            return;
        }
        sessionGeneration++;
        api.setCsrfToken(data.csrfToken);
        hideLoginOverlay();
        updateUserUI(data.user);
        // Reload data after login
        await loadDataAfterLogin();
    } catch (err) {
        showLoginError('网络错误，请重试');
    }
}

function showLoginError(msg) {
    if (els.loginError) {
        els.loginError.textContent = msg;
        els.loginError.classList.remove('hidden');
    }
}

async function handleLogout() {
    const logout = authFetch('/api/auth/logout', { method: 'POST' });
    resetSession();
    const response = await logout.catch(() => null);
    if (!response?.ok && response?.status !== 401) showToast('未能确认服务端已退出登录，请检查连接');
}

function resetSession(error) {
    sessionGeneration++;
    _dataFromServer = false;
    cancelSaves(error);
    clearEmergencyBackup();
    api.reset();
    appData = { categories: [], activeCategory: null };
    appSettings = mergeSettingsWithDefaults();
    uncachedIconReport = [];
    _brokenAssetIds.clear();
    isWarmingIconCache = false;
    isRetryingUncachedIcons = false;
    openFolderId = openFolderCategoryId = null;
    folderAnchorSnapshot = { folderId: null, rect: null, element: null };
    resetCategoryDragState();
    resetBookmarkDragState();
    cancelNavigation();
    dismissConfirm?.(false);
    document.getElementById('customConfirmOverlay')?.remove();
    hideBatchMoveMenu();
    hideCategoryContextMenu();
    hideBookmarkContextMenu();
    hideGridContextMenu();
    toggleBatchSelectMode(false);
    clearBookmarkSearch();
    closeMobileSidebar();
    for (const modal of document.querySelectorAll('.modal')) {
        modalAnimations.get(modal)?.forEach(animation => animation.cancel());
        modalAnimations.delete(modal);
        modal.classList.add('hidden');
    }
    document.body.classList.remove('modal-open');
    document.querySelectorAll('body > .bookmark-card.dragging, .folder-title-input').forEach(node => node.remove());
    if (els.folderModalTitle) els.folderModalTitle.style.display = '';
    for (const form of [els.bookmarkForm, els.categoryForm, els.profileForm, els.setupForm, els.searchForm]) {
        form?.reset();
    }
    for (const node of [els.bookmarkGrid, els.categoryList, els.bookmarkCategory, els.folderContent,
        els.folderModalTitle, els.uncachedIconList, els.searchResultsCount, els.iconCacheStatusText,
        document.getElementById('backupList'), document.getElementById('webnav-toast')]) {
        node?.replaceChildren();
    }
    if (els.backgroundImageInput) els.backgroundImageInput.value = '';
    if (els.importDataInput) els.importDataInput.value = '';
    if (els.importSourceSelect) els.importSourceSelect.value = IMPORT_SOURCES.EDGE_TAB;
    if (els.importModeSelect) els.importModeSelect.value = IMPORT_MODES.MERGE;
    if (els.searchEngineSelect) els.searchEngineSelect.value = appSettings.searchEngine;
    updateSearchPlaceholder(appSettings.searchEngine);
    resetModalState();
    resetAutoIconSelection({ hideContainers: true });
    resetCustomIconState();
    setIconPreviewSource('');
    populateSettingsForm();
    applyBackgroundFromSettings();
    hideSetupOverlay();
    closeUserMenu();
    updateUserUI(null);
    showLoginOverlay();
}

function toggleUserMenu() {
    if (els.userMenuPopup) {
        const isHidden = els.userMenuPopup.classList.contains('hidden');
        els.userMenuPopup.classList.toggle('hidden', !isHidden);
        if (!isHidden) return;
        // 点击外部关闭
        const closeOnClickOutside = (e) => {
            if (!els.userMenuPopup.contains(e.target) && e.target !== els.userMenuBtn) {
                closeUserMenu();
                document.removeEventListener('click', closeOnClickOutside, true);
            }
        };
        setTimeout(() => document.addEventListener('click', closeOnClickOutside, true), 0);
    }
}

function closeUserMenu() {
    if (els.userMenuPopup) els.userMenuPopup.classList.add('hidden');
}

function openProfileModal() {
    closeUserMenu();
    if (!currentUser) return;
    if (els.profileUsername) els.profileUsername.value = currentUser.username;
    if (els.profileCurrentPassword) els.profileCurrentPassword.value = '';
    if (els.profilePassword) els.profilePassword.value = '';
    if (els.profilePasswordConfirm) els.profilePasswordConfirm.value = '';
    if (els.profileInvalidateSessions) els.profileInvalidateSessions.checked = true;
    if (els.profileError) els.profileError.classList.add('hidden');
    if (els.profileSuccess) els.profileSuccess.classList.add('hidden');
    if (els.profileModal) els.profileModal.classList.remove('hidden');
}

function closeProfileModal() {
    if (els.profileModal) els.profileModal.classList.add('hidden');
}

async function handleProfileSubmit(e) {
    e.preventDefault();
    if (els.profileError) els.profileError.classList.add('hidden');
    if (els.profileSuccess) els.profileSuccess.classList.add('hidden');

    const newUsername = (els.profileUsername?.value || '').trim();
    const newPassword = els.profilePassword?.value || '';
    const confirmPassword = els.profilePasswordConfirm?.value || '';
    const invalidateOthers = els.profileInvalidateSessions?.checked ?? true;

    if (!VALID_USERNAME.test(newUsername)) {
        showProfileError('用户名限 1 到 64 个汉字、字母、数字、下划线、连字符或点');
        return;
    }
    if (newPassword && newPassword !== confirmPassword) {
        showProfileError('两次密码输入不一致');
        return;
    }

    const payload = { username: newUsername };
    if (newPassword) {
        if (!validPassword(newPassword)) return showProfileError('密码至少 8 个字符且不能全为空白');
        const currentPassword = els.profileCurrentPassword?.value;
        if (!currentPassword) return showProfileError('请输入当前密码');
        payload.currentPassword = currentPassword;
        payload.password = newPassword;
        payload.invalidateOtherSessions = invalidateOthers;
    }

    const generation = sessionGeneration;
    try {
        const resp = await authFetch('/api/auth/profile', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (generation !== sessionGeneration) return;
        if (!resp.ok || !data.ok) {
            showProfileError(data.error || '更新失败');
            return;
        }
        api.setCsrfToken(data.csrfToken);
        updateUserUI(data.user);
        if (els.profileSuccess) {
            els.profileSuccess.textContent = '资料已更新';
            els.profileSuccess.classList.remove('hidden');
        }
        if (els.profileCurrentPassword) els.profileCurrentPassword.value = '';
        if (els.profilePassword) els.profilePassword.value = '';
        if (els.profilePasswordConfirm) els.profilePasswordConfirm.value = '';
    } catch (err) {
        showProfileError('网络错误，请重试');
    }
}

function showProfileError(msg) {
    if (els.profileError) {
        els.profileError.textContent = msg;
        els.profileError.classList.remove('hidden');
    }
}

async function loadDataAfterLogin() {
    const generation = sessionGeneration;
    _dataFromServer = false;
    try {
        if (!await loadData({ initial: true })) return;
    } catch (error) {
        if (generation !== sessionGeneration) return;
        const backup = tryRestoreEmergencyBackup();
        appSettings = mergeSettingsWithDefaults(backup?.[STORAGE_KEYS.SETTINGS]);
        appData = backup?.[STORAGE_KEYS.DATA] || { categories: [], activeCategory: null };
        showToast('读取数据失败，已暂停保存，请重新加载', 6000);
        console.warn('读取数据失败', error);
    }
    setupLocalOnlyUi();
    setupEventListeners();
    syncResponsiveLayout();
    await renderSnapshot();
    if (generation !== sessionGeneration) return;

    const container = document.querySelector('.container');
    if (container) {
        requestAnimationFrame(() => {
            requestAnimationFrame(() => {
                container.classList.add('visible');
                document.body.classList.add('bg-ready');
            });
        });
    }
    if (_dataFromServer && !api.isLocalExtension()) {
        setTimeout(async () => {
            if (generation !== sessionGeneration) return;
            await warmIconCacheForBookmarks();
            if (generation === sessionGeneration) auditIconCacheStatus();
        }, 600);
    }
}

async function renderSnapshot() {
    renderApp({ skipAnimation: true });
    if (bookmarkSearchState.isSearching) performBookmarkSearch(bookmarkSearchState.query);
    if (els.searchEngineSelect) els.searchEngineSelect.value = appSettings.searchEngine;
    updateSearchPlaceholder(appSettings.searchEngine);
    updateBackgroundControlsUI();
    await applyBackgroundFromSettings();
}

function setupAuthEventListeners() {
    if (els.loginForm) els.loginForm.addEventListener('submit', handleLogin);
    if (els.userMenuBtn) els.userMenuBtn.addEventListener('click', toggleUserMenu);
    if (els.userLogoutBtn) els.userLogoutBtn.addEventListener('click', handleLogout);
    if (els.userProfileBtn) els.userProfileBtn.addEventListener('click', openProfileModal);
    if (els.cancelProfileBtn) els.cancelProfileBtn.addEventListener('click', closeProfileModal);
    if (els.profileForm) els.profileForm.addEventListener('submit', handleProfileSubmit);

    // 首次设置表单
    if (els.setupForm) els.setupForm.addEventListener('submit', handleSetup);
    if (els.setupContinueBtn) els.setupContinueBtn.addEventListener('click', handleSetupContinue);
    els.setupCopyTokenBtn?.addEventListener('click', copySetupToken);

    // 监听 401 事件（来自 chrome-adapter.js）
    window.addEventListener('webnav:unauthorized', event => {
        resetSession(event.detail ?? undefined);
        if (event.detail?.code === 'ACCOUNT_MISMATCH') showLoginError('当前登录账户已切换，请刷新页面');
    });

    // 点击模态框外部关闭 profile modal
    if (els.profileModal) {
        els.profileModal.addEventListener('click', (e) => {
            if (e.target === els.profileModal) closeProfileModal();
        });
    }
}

function showSetupOverlay() {
    if (els.setupOverlay) els.setupOverlay.classList.remove('hidden');
    if (els.setupUsername) els.setupUsername.focus();
}

function hideSetupOverlay() {
    if (els.setupOverlay) els.setupOverlay.classList.add('hidden');
    if (els.setupTokenValue) els.setupTokenValue.textContent = '';
    els.setupForm?.reset();
}

async function copySetupToken() {
    const token = els.setupTokenValue?.textContent;
    if (!token) return;
    if (window.isSecureContext && navigator.clipboard?.writeText) {
        try {
            await navigator.clipboard.writeText(token);
            showToast('令牌已复制');
            return;
        } catch (_) {}
    }
    if (els.setupTokenValue.textContent !== token) return;
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(els.setupTokenValue);
    selection.removeAllRanges();
    selection.addRange(range);
    try {
        if (document.execCommand('copy')) {
            selection.removeAllRanges();
            showToast('令牌已复制');
            return;
        }
    } catch (_) {}
    showToast('已选中令牌，请手动复制');
}

async function handleSetup(e) {
    e.preventDefault();
    const username = (els.setupUsername?.value || '').trim();
    const password = els.setupPassword?.value || '';
    const confirmPassword = els.setupPasswordConfirm?.value || '';

    if (!VALID_USERNAME.test(username)) return showSetupError('用户名限 1 到 64 个汉字、字母、数字、下划线、连字符或点');
    if (!validPassword(password)) return showSetupError('密码至少 8 个字符且不能全为空白');
    if (password !== confirmPassword) { showSetupError('两次密码输入不一致'); return; }

    if (els.setupSubmitBtn) els.setupSubmitBtn.disabled = true;
    try {
        const resp = await authFetch('/api/setup/init', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ username, password })
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
            showSetupError(data.error || '初始化失败');
            if (els.setupSubmitBtn) els.setupSubmitBtn.disabled = false;
            return;
        }
        api.setCsrfToken(data.csrfToken);
        if (els.setupTokenValue) els.setupTokenValue.textContent = data.token;
        if (els.setupFormView) els.setupFormView.classList.add('hidden');
        if (els.setupTokenView) els.setupTokenView.classList.remove('hidden');
        // 更新用户状态（已自动登录）
        if (data.user) updateUserUI(data.user);
    } catch (err) {
        showSetupError('网络错误，请重试');
        if (els.setupSubmitBtn) els.setupSubmitBtn.disabled = false;
    }
}

function showSetupError(msg) {
    if (els.setupError) {
        els.setupError.textContent = msg;
        els.setupError.classList.remove('hidden');
    }
}

async function handleSetupContinue() {
    hideSetupOverlay();
    await loadDataAfterLogin();
}

function isMobileLayout() {
    return window.innerWidth < MOBILE_LAYOUT_BREAKPOINT;
}

function shouldEnableDragByPointerType(pointerType) {
    // iOS/iPadOS Safari 在 touch 指针下对 draggable 支持不稳定，
    // 会影响点击与滚动，触摸场景关闭拖拽激活，仅保留鼠标/触控笔。
    return pointerType === 'mouse' || pointerType === 'pen';
}

function updateMobileSidebarTopOffset() {
    const root = document.documentElement;
    if (!root) return;
    const defaultTop = 94;
    if (!els.header) {
        root.style.setProperty('--mobile-sidebar-top', `${defaultTop}px`);
        return;
    }
    const rect = els.header.getBoundingClientRect();
    const calculatedTop = Number.isFinite(rect.bottom)
        ? Math.max(defaultTop, Math.round(rect.bottom + 8))
        : defaultTop;
    root.style.setProperty('--mobile-sidebar-top', `${calculatedTop}px`);
}

function updateSidebarToggleButton() {
    if (!els.sidebarToggleBtn) return;
    const expanded = isMobileLayout() && isMobileSidebarOpen;
    els.sidebarToggleBtn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    els.sidebarToggleBtn.setAttribute('aria-label', expanded ? '收起分类栏' : '显示分类栏');
    els.sidebarToggleBtn.textContent = expanded ? '✕ 收起' : '☰ 分类';
}

function applyResponsiveSidebarState() {
    const mobile = isMobileLayout();
    if (!mobile) {
        isMobileSidebarOpen = false;
        document.body.classList.remove('sidebar-open');
    } else {
        document.body.classList.toggle('sidebar-open', isMobileSidebarOpen);
    }
    updateSidebarToggleButton();
}

function syncResponsiveLayout() {
    updateMobileSidebarTopOffset();
    applyResponsiveSidebarState();
}

function scheduleResponsiveLayoutSync() {
    if (responsiveLayoutFrame) return;
    responsiveLayoutFrame = requestAnimationFrame(() => {
        responsiveLayoutFrame = null;
        syncResponsiveLayout();
    });
}

function openMobileSidebar() {
    if (!isMobileLayout()) return;
    closeUserMenu();
    isMobileSidebarOpen = true;
    applyResponsiveSidebarState();
}

function closeMobileSidebar(options = {}) {
    const { focusToggle = false } = options;
    isMobileSidebarOpen = false;
    applyResponsiveSidebarState();
    if (focusToggle && els.sidebarToggleBtn) {
        els.sidebarToggleBtn.focus();
    }
}

function toggleMobileSidebar(forceOpen) {
    const nextOpen = typeof forceOpen === 'boolean' ? forceOpen : !isMobileSidebarOpen;
    if (nextOpen) {
        openMobileSidebar();
    } else {
        closeMobileSidebar();
    }
}

function setupLocalOnlyUi() {
    appSettings.storageMode = STORAGE_MODES.BROWSER;
    appSettings.background = normalizeBackgroundSettings(appSettings.background);

    const browserRadio = Array.from(els.storageModeRadios || []).find(r => r.value === STORAGE_MODES.BROWSER);
    if (browserRadio) {
        browserRadio.checked = true;
        browserRadio.disabled = false;
    }

    toggleSettingsSection(els.browserStorageInfo, true);

    if (els.bgSourceTip) {
        els.bgSourceTip.textContent = '本地模式：所有数据保存在当前网站的数据库中，可通过导出 JSON 迁移。';
    }
    if (els.applySettingsBtn) {
        els.applySettingsBtn.textContent = '保存';
    }
}

// 初始化
document.addEventListener('DOMContentLoaded', async () => {
    await initializeApp();
});

async function loadLocalExtension() {
    hideLoginOverlay();
    hideSetupOverlay();
    closeUserMenu();
    els.userMenuBtn?.classList.add('hidden');
    await loadDataAfterLogin();
}

async function initializeApp() {
    syncThemeWithSystem();
    if (api.isLocalExtension()) return loadLocalExtension();
    setupAuthEventListeners();

    // ---- 检查是否需要首次设置 ----
    try {
        const setupResp = await authFetch('/api/setup/status');
        if (setupResp.ok) {
            const setupData = await setupResp.json();
            if (setupData.ok && setupData.needsSetup) {
                showSetupOverlay();
                const container = document.querySelector('.container');
                if (container) {
                    requestAnimationFrame(() => {
                        requestAnimationFrame(() => {
                            container.classList.add('visible');
                            document.body.classList.add('bg-ready');
                        });
                    });
                }
                return;
            }
        }
    } catch (_) {}

    // ---- 认证检查 ----
    const user = await checkAuth();
    if (!user) {
        showLoginOverlay();
        // 仍然渲染基础 UI（空状态）
        const container = document.querySelector('.container');
        if (container) {
            requestAnimationFrame(() => {
                requestAnimationFrame(() => {
                    container.classList.add('visible');
                    document.body.classList.add('bg-ready');
                });
            });
        }
        return;
    }
    updateUserUI(user);
    await loadDataAfterLogin();
}

// 检查并同步最新数据（页面重新可见时调用）
async function checkAndSyncLatestData() {
    if ((!currentUser && !api.isLocalExtension()) || pendingSave || activeSave || unsavedSnapshot || importing) return;
    try {
        if (await loadData({ sync: true })) await renderSnapshot();
    } catch (error) {
        console.warn('检查数据更新失败', error);
    }
}

function updateSearchPlaceholder(engine) {
    if (!els.searchInput) return;
    const names = {
        google: 'Google',
        bing: 'Bing',
        baidu: '百度',
        yahoo: 'Yahoo'
    };
    els.searchInput.placeholder = `搜索 ${names[engine] || '...'}`;
}

// --- 数据操作 ---

function restoreLegacyBackgroundImage(settings, legacyImage) {
    const mergedSettings = mergeSettingsWithDefaults(settings);
    if (!mergedSettings.background.image && legacyImage) {
        mergedSettings.background = normalizeBackgroundSettings({ ...mergedSettings.background, image: legacyImage });
    }
    return mergedSettings;
}

function saveSettings() {
    return saveData();
}

let _dataFromServer = false;
const LOCAL_VERSION_KEY = 'MyLocalNewTabVersion';
let storageVersion;
let localRevision = 0;
let readSequence = 0;
let importing = false;
let saveDataDebounceTimer = null;
let pendingSave = null;
let activeSave = null;
let unsavedSnapshot = null;

function setImporting(busy) {
    importing = busy;
    document.body.inert = busy;
    if (busy) readSequence++;
}

function backupKey() {
    const owner = api.isLocalExtension() ? 'extension' : currentUser?.id;
    return owner == null ? null : `MyLocalNewTab_emergency_backup:${getApiBaseUrl() || location.origin}:${owner}`;
}

function writeEmergencyBackup(snapshot) {
    const key = backupKey();
    if (!key || !snapshot) return;
    try {
        localStorage.setItem(key, JSON.stringify({ id: snapshot.id, items: snapshot.items }));
    } catch (error) {
        console.warn('紧急备份写入失败', error);
    }
}

/**
 * 尝试从 localStorage 中恢复紧急备份数据。
 * beforeunload 事件中会将未保存的数据写入 localStorage 作为紧急备份，
 * 当从服务器加载数据失败时，可以用此函数恢复。
 * @returns {object|null} 恢复的数据快照，或 null
 */
function tryRestoreEmergencyBackup() {
    try {
        const key = backupKey();
        const parsed = key && JSON.parse(localStorage.getItem(key));
        if (!parsed) return null;
        const snapshot = parseMyLocalNewTabData(parsed.items[STORAGE_KEYS.DATA]);
        if (snapshot) return { ...parsed.items, [STORAGE_KEYS.DATA]: snapshot };
    } catch (e) {
        console.warn('tryRestoreEmergencyBackup: 解析备份失败', e);
    }
    return null;
}

/**
 * 清除紧急备份（数据成功保存到服务器后调用）。
 */
function clearEmergencyBackup(id) {
    try {
        const key = backupKey();
        if (key && (!id || JSON.parse(localStorage.getItem(key))?.id === id)) localStorage.removeItem(key);
    } catch (_) {}
}

function readStorage(keys) {
    return new Promise((resolve, reject) => {
        api.storage.get(keys, (items, version) => {
            const error = api.lastError;
            if (error) return reject(new Error(error.message));
            resolve({ items, version: version ?? items[LOCAL_VERSION_KEY] ?? 0 });
        });
    });
}

async function loadData({ initial = false, sync = false } = {}) {
    const request = ++readSequence;
    const revision = localRevision;
    const keys = Object.values(STORAGE_KEYS);
    if (api.isLocalExtension()) keys.push(LOCAL_VERSION_KEY);
    const { items, version } = await readStorage(keys);
    if (request !== readSequence || revision !== localRevision) return false;
    if (sync && _dataFromServer && version <= storageVersion) return false;
    const rawSettings = items[STORAGE_KEYS.SETTINGS];
    const settings = restoreLegacyBackgroundImage(rawSettings, items[STORAGE_KEYS.BACKGROUND_IMAGE]);
    const hasData = Object.hasOwn(items, STORAGE_KEYS.DATA);
    const data = hasData ? parseMyLocalNewTabData(items[STORAGE_KEYS.DATA], { stored: true }) : deepClone(DEFAULT_DATA);
    if (!data) throw new Error('书签快照格式无效');
    if (!hasData && version > 0) data.categories[0].bookmarks = [];
    if (hasData && data.background && !rawSettings?.background) settings.background = data.background;
    if (hasData && data.uiOpacity !== undefined && rawSettings?.uiOpacity == null) settings.uiOpacity = data.uiOpacity;
    if (initial) data.activeCategory = data.categories[0]?.id || null;
    if (sync && data.categories.some(cat => cat.id === appData.activeCategory)) {
        data.activeCategory = appData.activeCategory;
    }
    storageVersion = version;
    _dataFromServer = true;
    appSettings = settings;
    appData = attachBackgroundToData(data);
    return true;
}

function cancelSaves(error = new Error('会话已切换')) {
    readSequence++;
    clearTimeout(saveDataDebounceTimer);
    saveDataDebounceTimer = null;
    pendingSave?.reject(error);
    activeSave?.reject(error);
    pendingSave = activeSave = unsavedSnapshot = null;
    storageVersion = undefined;
    setImporting(false);
}

function snapshotItems(data, settings) {
    const storedSettings = mergeSettingsWithDefaults(settings);
    delete storedSettings.customDomain;
    return {
        [STORAGE_KEYS.DATA]: { ...deepClone(data), background: storedSettings.background, uiOpacity: storedSettings.uiOpacity },
        [STORAGE_KEYS.SETTINGS]: storedSettings,
        [STORAGE_KEYS.BACKGROUND_IMAGE]: null
    };
}

function saveData({ immediate = false, staged = null, retry = false } = {}) {
    if (!_dataFromServer || (importing && !staged)) {
        const error = new Error(importing ? '正在导入或恢复数据' : '读取未完成，保存已暂停');
        const failed = Promise.reject(error);
        failed.catch(() => showToast(error.message));
        return failed;
    }
    localRevision++;
    if (!pendingSave) {
        const job = { generation: sessionGeneration, expectedUserId: currentUser?.id, keepalive: false };
        job.promise = new Promise((resolve, reject) => Object.assign(job, { resolve, reject }));
        job.promise.catch(error => {
            if (job.generation === sessionGeneration && error.code !== 'VERSION_CONFLICT' && error.status !== 409) {
                showToast(`保存失败，${error.message}`);
            }
        });
        pendingSave = job;
    }
    const job = pendingSave;
    job.snapshot = retry && unsavedSnapshot ? unsavedSnapshot : {
        id: generateId('save'),
        items: staged || snapshotItems(attachBackgroundToData(appData), appSettings),
        staged: !!staged
    };
    unsavedSnapshot = job.snapshot;
    clearTimeout(saveDataDebounceTimer);
    if (immediate || document.hidden) flushSaveData(document.hidden);
    else saveDataDebounceTimer = setTimeout(() => flushSaveData(), 50);
    return job.promise;
}

function flushSaveData(keepalive = false) {
    clearTimeout(saveDataDebounceTimer);
    saveDataDebounceTimer = null;
    if (keepalive && !unsavedSnapshot?.staged) writeEmergencyBackup(unsavedSnapshot);
    if (!pendingSave) return activeSave?.promise;
    const job = pendingSave;
    job.keepalive ||= keepalive;
    if (!activeSave) {
        activeSave = job;
        pendingSave = null;
        runSave(job);
    }
    return job.promise;
}

async function requireSavedData() {
    await flushSaveData();
    if (unsavedSnapshot) throw new Error('当前修改尚未保存，请先保存后重试');
}

async function runSave(job) {
    const { snapshot } = job;
    try {
        const version = await persistDataToArea(api.storage, snapshot.items, job.keepalive, job.expectedUserId);
        if (activeSave !== job) return;
        storageVersion = version;
        if (unsavedSnapshot === snapshot) unsavedSnapshot = null;
        clearEmergencyBackup(snapshot.id);
        job.resolve();
    } catch (error) {
        if (activeSave !== job) return;
        if (!snapshot.staged) writeEmergencyBackup(unsavedSnapshot);
        if (error.status === 409 || error.code === 'VERSION_CONFLICT') {
            _dataFromServer = false;
            pendingSave?.reject(error);
            pendingSave = unsavedSnapshot = null;
            showToast('其他窗口已修改数据，正在同步，请重新操作', 5000);
            try {
                if (await loadData({ sync: true })) await renderSnapshot();
            } catch (_) {
                showToast('同步失败，已暂停保存，请重新加载', 5000);
            }
        } else if (snapshot.staged && unsavedSnapshot === snapshot) {
            unsavedSnapshot = null;
        }
        job.reject(error);
    } finally {
        if (activeSave === job) {
            activeSave = null;
            if (pendingSave && !saveDataDebounceTimer) flushSaveData();
        }
    }
}

function persistDataToArea(area, items, keepalive = false, expectedUserId = currentUser?.id) {
    const expectedVersion = storageVersion;
    const write = (values, options) => new Promise((resolve, reject) => {
        const done = version => {
            const error = api.lastError;
            if (error) reject(error instanceof Error ? error : new Error(error.message));
            else resolve(version);
        };
        if (options) area.set(values, done, options);
        else area.set(values, done);
    });
    if (!api.isLocalExtension()) return write(items, { expectedVersion, expectedUserId, keepalive });

    const commit = async () => {
        const { version } = await readStorage([LOCAL_VERSION_KEY]);
        if (version !== expectedVersion) {
            throw Object.assign(new Error('其他标签页已修改数据'), { code: 'VERSION_CONFLICT' });
        }
        await write({ ...items, [LOCAL_VERSION_KEY]: version + 1 });
        return version + 1;
    };
    return navigator.locks ? navigator.locks.request('WebNav:storage:local', commit) : commit();
}

function generateId(prefix) {
    return `${prefix}_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
}

async function fetchWithTimeout(url, options = {}, timeoutMs = NETWORK_FETCH_TIMEOUT) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
        return await authFetch(url, { ...options, signal: controller.signal });
    } catch (error) {
        if (error.name === 'AbortError') {
            throw new Error(`请求超时 (${timeoutMs}ms)`);
        }
        throw error;
    } finally {
        clearTimeout(timer);
    }
}

async function readBitmapAsset(response) {
    const data = await response.json().catch(() => null);
    if (!response.ok || !data?.ok) throw new Error(data?.error || `HTTP ${response.status}`);
    if (!isBitmapMime(data.mime)) throw new Error('服务器返回的图片类型无效');
    const path = safeImageUrl(data.path || data.url);
    if (!isPersistedAssetPath(path)) throw new Error('服务器返回的图片地址无效');
    return path;
}

async function persistBlobAsset(blob, { fileName = '', sourceUrl = '' } = {}) {
    if (!blob?.size || (blob.type && !isBitmapMime(blob.type))) return '';
    if (api.isLocalExtension()) return blobToDataUrl(blob);
    const query = new URLSearchParams();
    if (fileName) query.set('filename', fileName);
    if (sourceUrl) query.set('source_url', sourceUrl);
    const response = await fetchWithTimeout(`/api/assets?${query.toString()}`, {
        method: 'POST',
        headers: {
            'Content-Type': blob.type || 'application/octet-stream'
        },
        body: blob
    }, NETWORK_FETCH_TIMEOUT);
    return readBitmapAsset(response);
}

async function persistDataUrlAsset(dataUrl, options = {}) {
    const blob = dataUrlToBlob(dataUrl);
    if (!blob) return '';
    return persistBlobAsset(blob, options);
}

async function fetchExternalAssetToLocal(sourceUrl, { maxBytes = DEFAULT_EXTERNAL_FETCH_MAX_BYTES } = {}) {
    if (api.isLocalExtension()) {
        const response = await _safeFetch(sourceUrl);
        if (!response?.ok) return '';
        const blob = await response.blob();
        return blob.type && blob.size <= maxBytes ? persistBlobAsset(blob) : '';
    }
    const response = await fetchWithTimeout('/api/assets/fetch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            url: sourceUrl,
            maxBytes
        })
    }, NETWORK_FETCH_TIMEOUT);
    return readBitmapAsset(response);
}

async function fetchExternalTextViaProxy(sourceUrl, { maxBytes = DEFAULT_EXTERNAL_TEXT_FETCH_MAX_BYTES } = {}) {
    if (api.isLocalExtension()) return null;
    try {
        const response = await fetchWithTimeout('/api/fetch/text', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                url: sourceUrl,
                maxBytes
            })
        }, NETWORK_FETCH_TIMEOUT);
        if (!response.ok) {
            return null;
        }
        const data = await response.json();
        const text = typeof data?.text === 'string' ? data.text : '';
        if (!text) return null;
        return {
            text,
            finalUrl: data?.finalUrl || sourceUrl,
            contentType: data?.contentType || ''
        };
    } catch (error) {
        return null;
    }
}

function resolveIconDisplayUrl(src) {
    if (!src) return '';
    return resolveAssetDisplayUrl(safeIconUrl(src));
}

function safeIconUrl(src) {
    if (typeof src === 'string' && /^(?:icons\/default\.svg|\/?default_icons\/[\w.-]+\.(?:png|jpe?g|ico|gif|avif|webp))$/i.test(src)) {
        return src;
    }
    return safeImageUrl(src);
}

function resolveBookmarkIcon(bookmark) {
    return resolveIconDisplayUrl(bookmark.icon) || 'icons/default.svg';
}

/**
 * 尝试将外部图标 URL 下载并持久化到本地数据库。
 * 返回本地 asset 路径（成功）或 null（失败）。
 */
async function cacheIconIfNeeded(src) {
    if (api.isLocalExtension()) return null;
    const target = httpUrl(src);
    if (!target || isPersistedAssetPath(target.pathname)) return null;
    const targetSrc = target.href;
    const generation = sessionGeneration;

    // 1. 直接客户端 fetch
    const persisted = await _tryClientFetchAndPersist(targetSrc);
    if (generation !== sessionGeneration || persisted) return persisted;

    // 2. 服务端代理下载（无 CORS 限制）
    try {
        const serverCached = await fetchExternalAssetToLocal(targetSrc, { maxBytes: MAX_CACHED_ICON_BYTES });
        if (serverCached) return serverCached;
    } catch (_) {}

    return null;
}

async function _tryClientFetchAndPersist(fetchUrl) {
    const generation = sessionGeneration;
    try {
        const response = await _safeFetch(fetchUrl, { cache: 'force-cache' });
        if (!response?.ok) return null;
        const blob = await response.blob();
        if (generation !== sessionGeneration || !blob.type || blob.size > MAX_CACHED_ICON_BYTES) return null;
        return await persistBlobAsset(blob, { sourceUrl: fetchUrl });
    } catch (error) {
        console.warn('客户端 fetch 图标失败', fetchUrl, error);
        return null;
    }
}

async function cleanupOrphanAssets() {
    if (!_dataFromServer || api.isLocalExtension()) return;
    try {
        const response = await fetchWithTimeout('/api/assets/cleanup', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ graceDays: 30 })
        }, NETWORK_FETCH_TIMEOUT);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
    } catch (error) {
        // 清理失败不影响正常使用
        console.warn('资产清理请求失败:', error);
    }
}

let isWarmingIconCache = false;
/**
 * 预热书签图标缓存
 * 缓存每个书签的主图标，确保图标保存到数据库
 */
async function warmIconCacheForBookmarks() {
    if (isWarmingIconCache || !_dataFromServer || importing || api.isLocalExtension()) return;
    const generation = sessionGeneration;
    const target = appData;
    if (!appData || !Array.isArray(appData.categories)) return;
    isWarmingIconCache = true;
    
    try {
        // 收集需要缓存的外部图标 URL
        const entries = []; // { bookmark, originalIcon }
        appData.categories.forEach(cat => {
            walkCategoryBookmarks(cat, (bm) => {
                const icon = bm.icon;
                if (icon?.startsWith('http')) {
                    entries.push({ bookmark: bm, originalIcon: icon });
                }
            });
        });
        if (!entries.length) return;
        
        const BATCH_SIZE = 10;
        let dataChanged = false;

        for (let i = 0; i < entries.length; i += BATCH_SIZE) {
            if (target !== appData || importing) return;
            const batch = entries.slice(i, i + BATCH_SIZE);
            const results = await Promise.all(batch.map(async (entry) => {
                const localPath = await cacheIconIfNeeded(entry.originalIcon);
                if (localPath && target === appData && !importing && entry.bookmark.icon === entry.originalIcon) {
                    entry.bookmark.icon = localPath;
                    return true;
                }
                return false;
            }));
            if (results.some(Boolean)) {
                dataChanged = true;
            }
        }

        if (dataChanged && target === appData && !importing) {
            saveData({ immediate: true });
            renderBookmarks();
            refreshOpenFolderView();
        }
    } finally {
        if (generation === sessionGeneration) isWarmingIconCache = false;
    }
}

/**
 * 后台异步缓存 favicon 图标（不阻塞保存流程）。
 * 缓存完成后自动更新书签数据并刷新UI。
 */
// ===== 图标缓存诊断 =====
let uncachedIconReport = []; // { bookmarkId, title, url, icon, uncachedUrls[], status:'pending'|'ok'|'fail' }
let isRetryingUncachedIcons = false;

/**
 * 判断某个图标 URL 是否已成功缓存到本地。
 * 返回 true 表示已缓存到本地（本地资源路径、data URL 等）。
 */
// Set of persisted asset IDs that failed to load (broken/deleted on server).
// Populated by attachIconErrorHandler when an /assets/ URL triggers onerror.
const _brokenAssetIds = new Set();

function isIconCachedLocally(src) {
    if (!src || typeof src !== 'string') return true; // 空值视为无需缓存
    // icons/default.svg is a generic fallback, NOT a real cached icon for the bookmark
    if (src === 'icons/default.svg') return false;
    if (src.startsWith('data:')) return true;
    if (src.startsWith('icons/')) return true;
    if (src.startsWith('chrome-extension://') || src.startsWith('moz-extension://')) return true;
    if (isPersistedAssetPath(src)) {
        // Check if this asset is known to be broken (deleted from server)
        const assetMatch = src.match(/\/assets\/([0-9a-f]{32})/i);
        if (assetMatch && _brokenAssetIds.has(assetMatch[1])) {
            return false;
        }
        return true;
    }
    return false;
}

/**
 * 审计所有书签的图标缓存状态。
 * 收集未缓存到本地的图标列表，输出控制台日志，更新 uncachedIconReport。
 */
function auditIconCacheStatus() {
    if (!appData || !Array.isArray(appData.categories)) return;

    const report = [];
    let totalBookmarks = 0;
    let cachedBookmarks = 0;

    appData.categories.forEach(cat => {
        walkCategoryBookmarks(cat, (bm) => {
            if (bm.type === 'folder') return; // 文件夹本身没有图标
            totalBookmarks++;

            const uncachedUrls = [];
            // 只检查主图标（备选图标是降级方案，不影响缓存状态判断）
            if (!isIconCachedLocally(bm.icon)) {
                uncachedUrls.push(bm.icon);
            }

            if (uncachedUrls.length > 0) {
                report.push({
                    bookmarkId: bm.id,
                    title: bm.title || '(无标题)',
                    url: bm.url || '',
                    icon: bm.icon,
                    uncachedUrls,
                    status: 'pending' // pending | ok | fail
                });
            } else {
                cachedBookmarks++;
            }
        });
    });

    uncachedIconReport = report;

    // 控制台日志输出
    if (report.length === 0) {
        console.log(`%c✅ 图标缓存状态：全部 ${totalBookmarks} 个书签的图标已缓存到本地`, 'color: #4caf50; font-weight: bold;');
    } else {
        console.group(`%c⚠️ 图标缓存状态：${report.length}/${totalBookmarks} 个书签的图标未缓存`, 'color: #ff9800; font-weight: bold;');
        report.forEach(entry => {
            console.warn(
                `📌 ${entry.title} (${entry.url})\n` +
                `   未缓存图标 (${entry.uncachedUrls.length}):`,
                entry.uncachedUrls
            );
        });
        console.groupEnd();
    }

    // 更新 UI（如果设置面板打开中）
    updateIconCacheStatusUI();
}

/**
 * 更新图标缓存诊断 UI 的显示状态。
 */
function updateIconCacheStatusUI() {
    if (!els.iconCacheStatusText) return;

    let totalBookmarks = 0;
    if (appData && Array.isArray(appData.categories)) {
        appData.categories.forEach(cat => {
            walkCategoryBookmarks(cat, (bm) => {
                if (bm.type !== 'folder') totalBookmarks++;
            });
        });
    }

    const uncachedCount = uncachedIconReport.length;
    const cachedCount = totalBookmarks - uncachedCount;

    if (uncachedCount === 0) {
        els.iconCacheStatusText.textContent = `✅ 全部 ${totalBookmarks} 个图标已缓存`;
        els.iconCacheStatusText.className = 'icon-cache-status-text all-cached';
        if (els.retryUncachedIconsBtn) {
            els.retryUncachedIconsBtn.textContent = '检查并重试';
            els.retryUncachedIconsBtn.disabled = isRetryingUncachedIcons;
        }
    } else {
        els.iconCacheStatusText.textContent = `⚠️ ${uncachedCount} 个图标未缓存（共 ${totalBookmarks} 个）`;
        els.iconCacheStatusText.className = 'icon-cache-status-text has-uncached';
        if (els.retryUncachedIconsBtn) {
            els.retryUncachedIconsBtn.textContent = `重试未缓存 (${uncachedCount})`;
            els.retryUncachedIconsBtn.disabled = isRetryingUncachedIcons;
        }
    }

    // 渲染未缓存列表
    renderUncachedIconList();
}

/**
 * 渲染未缓存图标列表 UI。
 */
function renderUncachedIconList() {
    if (!els.uncachedIconList) return;

    if (uncachedIconReport.length === 0) {
        els.uncachedIconList.classList.add('hidden');
        els.uncachedIconList.innerHTML = '';
        return;
    }

    els.uncachedIconList.classList.remove('hidden');
    els.uncachedIconList.innerHTML = '';

    uncachedIconReport.forEach((entry, idx) => {
        const item = document.createElement('div');
        item.className = 'uncached-icon-item';
        item.dataset.index = idx;

        // 图标预览
        const img = document.createElement('img');
        const resolvedSrc = resolveBookmarkIcon(entry);
        img.src = resolvedSrc;
        img.onerror = () => { img.src = 'icons/default.svg'; img.onerror = null; };
        item.appendChild(img);

        // 信息区
        const info = document.createElement('div');
        info.className = 'uncached-bm-info';
        const titleEl = document.createElement('div');
        titleEl.className = 'uncached-bm-title';
        titleEl.textContent = entry.title;
        titleEl.title = entry.title;
        info.appendChild(titleEl);
        const urlEl = document.createElement('div');
        urlEl.className = 'uncached-bm-url';
        urlEl.textContent = entry.url;
        urlEl.title = entry.url;
        info.appendChild(urlEl);
        item.appendChild(info);

        // 状态标签
        const statusEl = document.createElement('span');
        statusEl.className = 'uncached-bm-status status-' + entry.status;
        if (entry.status === 'ok') {
            statusEl.textContent = '已缓存';
        } else if (entry.status === 'fail') {
            statusEl.textContent = '失败';
        } else {
            statusEl.textContent = `${entry.uncachedUrls.length} 个未缓存`;
        }
        item.appendChild(statusEl);

        // 单个重试按钮
        const retryBtn = document.createElement('button');
        retryBtn.className = 'retry-single-btn';
        retryBtn.textContent = '↻';
        retryBtn.title = '重试缓存此图标';
        retryBtn.disabled = entry.status === 'ok' || isRetryingUncachedIcons;
        retryBtn.addEventListener('click', () => retrySingleBookmarkIcon(idx));
        item.appendChild(retryBtn);

        els.uncachedIconList.appendChild(item);
    });
}

/**
 * 重试单个书签的图标缓存。
 */
async function retrySingleBookmarkIcon(reportIndex) {
    const target = appData;
    const entry = uncachedIconReport[reportIndex];
    if (!entry || entry.status === 'ok') return;

    const loc = findBookmarkLocation(entry.bookmarkId);
    if (!loc || !loc.bookmark) {
        entry.status = 'fail';
        renderUncachedIconList();
        return;
    }

    const bm = loc.bookmark;
    entry.status = 'pending';
    renderUncachedIconList();

    try {
        // 完整刷新：扫描候选 + 择优 + 缓存，失败则回退到原有逻辑
        const localPath = await refreshBookmarkIcon(bm);
        if (target !== appData) return;

        if (localPath) {
            saveData({ immediate: true });
        }

        // 重新检查主图标是否已缓存
        const stillUncached = [];
        if (!isIconCachedLocally(bm.icon)) stillUncached.push(bm.icon);

        if (stillUncached.length === 0) {
            entry.status = 'ok';
            entry.uncachedUrls = [];
        } else {
            entry.status = 'fail';
            entry.uncachedUrls = stillUncached;
        }
    } catch (error) {
        console.warn(`重试缓存图标失败 [${entry.title}]:`, error);
        entry.status = 'fail';
    }

    renderUncachedIconList();
    updateIconCacheStatusUI();
    renderBookmarks();
    refreshOpenFolderView();
}

/**
 * 批量重试所有未缓存的图标。
 * 不阻塞 UI，分批并发执行。
 */
async function retryUncachedIcons() {
    if (isRetryingUncachedIcons) return;
    const generation = sessionGeneration;

    // 先刷新审计
    auditIconCacheStatus();
    if (uncachedIconReport.length === 0) return;

    isRetryingUncachedIcons = true;
    const total = uncachedIconReport.length;
    let completed = 0;

    if (els.retryUncachedIconsBtn) {
        els.retryUncachedIconsBtn.disabled = true;
        els.retryUncachedIconsBtn.textContent = `重试中 0/${total}...`;
    }

    const BATCH_SIZE = 10;
    let anyChanged = false;

    for (let i = 0; i < uncachedIconReport.length; i += BATCH_SIZE) {
        const batch = uncachedIconReport.slice(i, i + BATCH_SIZE);
        const tasks = batch.map(async (entry) => {
            if (entry.status === 'ok') return;

            const loc = findBookmarkLocation(entry.bookmarkId);
            if (!loc || !loc.bookmark) {
                entry.status = 'fail';
                return;
            }

            const bm = loc.bookmark;
            try {
                // 完整刷新：扫描候选 + 择优 + 缓存，失败则回退到原有逻辑
                const localPath = await refreshBookmarkIcon(bm);
                if (localPath) {
                    anyChanged = true;
                }

                // 重新检查主图标
                const stillUncached = [];
                if (!isIconCachedLocally(bm.icon)) stillUncached.push(bm.icon);

                if (stillUncached.length === 0) {
                    entry.status = 'ok';
                    entry.uncachedUrls = [];
                } else {
                    entry.status = 'fail';
                    entry.uncachedUrls = stillUncached;
                }
            } catch (error) {
                console.warn(`批量重试缓存图标失败 [${entry.title}]:`, error);
                entry.status = 'fail';
            }
        });

        await Promise.all(tasks);
        if (generation !== sessionGeneration) return;
        completed += batch.length;

        // 更新进度
        if (els.retryUncachedIconsBtn) {
            els.retryUncachedIconsBtn.textContent = `重试中 ${completed}/${total}...`;
        }
        renderUncachedIconList();
    }

    if (anyChanged) {
        saveData({ immediate: true });
        renderBookmarks();
        refreshOpenFolderView();
    }

    isRetryingUncachedIcons = false;

    // 最终审计刷新
    auditIconCacheStatus();
}

/**
 * 完整刷新单个书签的图标：根据 bm.url 重新扫描候选图标并择优缓存。
 * 走与编辑书签「刷新图标」相同的 fetchIconCandidates → prioritizeIconCandidates → cacheIconIfNeeded 流程。
 * 若完整刷新失败，回退到 cacheIconIfNeeded(bm.icon) 原有逻辑。
 * 返回最终的本地图标路径，若未缓存成功则返回 null。
 */
async function refreshBookmarkIcon(bm) {
    const target = appData;
    // 1. 尝试完整候选扫描 + 择优
    if (bm.url) {
        try {
            const urlObj = new URL(normalizeUrlInput(bm.url));
            const candidates = await fetchIconCandidates(urlObj);
            if (candidates && candidates.length > 0) {
                const sorted = prioritizeIconCandidates(candidates);
                // 依次尝试排序后的候选（最多前 3 个），直到一个缓存成功
                for (let i = 0; i < Math.min(sorted.length, 3); i++) {
                    if (target !== appData) return null;
                    const candidate = sorted[i];
                    if (!candidate.src || candidate.src.startsWith('data:')) continue;
                    try {
                        const localPath = await cacheIconIfNeeded(candidate.src);
                        if (localPath && !importing && target === appData) {
                            bm.icon = localPath;
                            return localPath;
                        }
                    } catch (_) {
                        // 当前候选失败，尝试下一个
                    }
                }
            }
        } catch (error) {
            console.warn(`完整刷新图标失败 [${bm.title || bm.url}]:`, error);
        }
    }

    if (target !== appData) return null;
    try {
        const localPath = await cacheIconIfNeeded(bm.icon);
        if (localPath && !importing && target === appData) {
            bm.icon = localPath;
            return localPath;
        }
    } catch (_) {}

    return null;
}

/**
 * 同步等待 favicon 图标缓存入库，保存完成后更新书签数据。
 * 用于保存书签时阻塞等待，确保关闭模态框前图标已入库。
 */
async function _syncCacheIcon(bookmarkId, originalIconUrl) {
    const target = appData;
    try {
        const localPath = await cacheIconIfNeeded(originalIconUrl);
        if (localPath && !importing && target === appData) {
            const loc = findBookmarkLocation(bookmarkId);
            if (loc?.bookmark.icon === originalIconUrl && originalIconUrl !== localPath) {
                loc.bookmark.icon = localPath;
                saveData({ immediate: true });
            }
        }
    } catch (error) {
        console.warn('同步图标缓存失败（将在下次预热时重试）:', error);
    }
}

/**
 * 同步等待自定义图标持久化入库。
 * 用于保存书签时阻塞等待，确保关闭模态框前图标已入库。
 */
async function _syncPersistCustomIcon(bookmarkId, dataUrl, title) {
    if (api.isLocalExtension()) return;
    const target = appData;
    try {
        const persistedUrl = await persistDataUrlAsset(dataUrl, {
            fileName: 'custom-icon.png',
            sourceUrl: `custom-icon:${title}`
        });
        if (persistedUrl && !importing && target === appData) {
            const loc = findBookmarkLocation(bookmarkId);
            if (loc && loc.bookmark && loc.bookmark.icon === dataUrl) {
                loc.bookmark.icon = persistedUrl;
                saveData({ immediate: true });
            }
        }
    } catch (error) {
        console.warn('同步自定义图标持久化失败，已保留 data URL。', error);
    }
}

// --- 渲染逻辑 ---

function renderApp(options = {}) {
    renderCategories(options);
    renderBookmarks(options);
    refreshOpenFolderView();
}

function getCategoryDragPlaceholder() {
    if (!categoryDragState.placeholder) {
        const ph = document.createElement('li');
        ph.className = 'category-placeholder';
        categoryDragState.placeholder = ph;
    }
    return categoryDragState.placeholder;
}

function removeCategoryDragPlaceholder() {
    if (categoryDragState.placeholder && categoryDragState.placeholder.parentNode) {
        categoryDragState.placeholder.parentNode.removeChild(categoryDragState.placeholder);
    }
    categoryDragState.placeholder = null;
}

function positionCategoryPlaceholder(targetLi, dropBefore = true) {
    if (!targetLi || targetLi.classList.contains('category-placeholder')) return;
    const parent = targetLi.parentNode;
    if (!parent) return;
    const placeholder = getCategoryDragPlaceholder();
    const referenceNode = dropBefore ? targetLi : targetLi.nextSibling;
    if (referenceNode === placeholder) return;
    parent.insertBefore(placeholder, referenceNode);
}

function positionCategoryPlaceholderAtEnd(listEl) {
    const placeholder = getCategoryDragPlaceholder();
    if (!listEl) return;
    if (placeholder.parentNode !== listEl || placeholder.nextSibling) {
        listEl.appendChild(placeholder);
    }
}

function computeCategoryInsertIndex(listEl) {
    if (!listEl) return -1;
    let index = 0;
    const children = Array.from(listEl.children);
    for (const child of children) {
        if (child === categoryDragState.placeholder) {
            return index;
        }
        if (child.dataset && child.dataset.id === categoryDragState.draggingId) {
            continue;
        }
        index += 1;
    }
    return index;
}

function resetCategoryDragState() {
    if (categoryDragState.timerId) {
        clearTimeout(categoryDragState.timerId);
        categoryDragState.timerId = null;
    }
    if (categoryDragState.draggingId && els.categoryList) {
        const draggingEl = els.categoryList.querySelector(`li[data-id="${escapeForSelector(categoryDragState.draggingId)}"]`);
        if (draggingEl) {
            draggingEl.dataset.dragActive = '0';
            draggingEl.classList.remove('dragging', 'drag-ready', 'invisible-drag-source');
            draggingEl.draggable = false;
        }
    }
    categoryDragState.draggingId = null;
    categoryDragState.dropHandled = false;
    removeCategoryDragPlaceholder();
}

function moveCategoryToIndex(categoryId, targetIndex) {
    const fromIndex = appData.categories.findIndex(c => c.id === categoryId);
    if (fromIndex === -1) return;
    const clampedTarget = Math.max(0, Math.min(targetIndex, appData.categories.length - 1));
    if (fromIndex === clampedTarget) return;
    const [cat] = appData.categories.splice(fromIndex, 1);
    appData.categories.splice(clampedTarget, 0, cat);
    // 分类顺序调整是用户主动操作，立即保存
    saveData({ immediate: true });
    renderCategories({ skipAnimation: true });
}

function handleCategoryListDrop(e) {
    if (!categoryDragState.draggingId) return;
    e.preventDefault();
    if (categoryDragState.dropHandled) {
        resetCategoryDragState();
        return;
    }
    categoryDragState.dropHandled = true;
    const targetIndex = computeCategoryInsertIndex(els.categoryList);
    if (targetIndex >= 0) {
        moveCategoryToIndex(categoryDragState.draggingId, targetIndex);
    }
    resetCategoryDragState();
}

function setupCategoryListDropzone() {
    if (!els.categoryList || els.categoryList.dataset.catDropSetup === '1') return;
    const listEl = els.categoryList;
    listEl.addEventListener('dragover', (e) => {
        if (!categoryDragState.draggingId) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const targetItem = e.target.closest('li');
        if (targetItem && targetItem.parentNode === listEl) {
            const rect = targetItem.getBoundingClientRect();
            const dropBefore = e.clientY < rect.top + rect.height / 2;
            positionCategoryPlaceholder(targetItem, dropBefore);
        } else {
            positionCategoryPlaceholderAtEnd(listEl);
        }
    });
    listEl.addEventListener('drop', handleCategoryListDrop);
    listEl.dataset.catDropSetup = '1';
}

function setupCategoryDragHandlers(li, categoryId) {
    li.dataset.dragActive = '0';
    li.draggable = false;
    const clearLongPress = () => {
        if (categoryDragState.timerId) {
            clearTimeout(categoryDragState.timerId);
            categoryDragState.timerId = null;
        }
        li.classList.remove('drag-ready');
        li.draggable = false;
    };
    const startLongPress = (event) => {
        if (!shouldEnableDragByPointerType(event.pointerType)) {
            return;
        }
        if (appData.categories.length <= 1) return;
        if ((event.pointerType === 'mouse' && event.button !== 0) || event.target.closest('.delete-cat')) {
            return;
        }
        clearLongPress();
        categoryDragState.timerId = setTimeout(() => {
            li.draggable = true;
            li.classList.add('drag-ready');
        }, DRAG_LONG_PRESS_MS);
    };
    li.addEventListener('pointerdown', startLongPress);
    li.addEventListener('pointerup', clearLongPress);
    li.addEventListener('pointerleave', clearLongPress);
    li.addEventListener('pointercancel', clearLongPress);

    li.addEventListener('dragstart', (e) => {
        if (!li.draggable) {
            e.preventDefault();
            return;
        }
        categoryDragState.draggingId = categoryId;
        categoryDragState.dropHandled = false;
        li.dataset.dragActive = '1';
        li.classList.add('dragging');
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', categoryId);
        const placeholder = getCategoryDragPlaceholder();
        if (li.parentNode) {
            li.parentNode.insertBefore(placeholder, li.nextSibling);
        }
        requestAnimationFrame(() => {
            li.classList.add('invisible-drag-source');
        });
    });

    li.addEventListener('dragover', (e) => {
        if (!categoryDragState.draggingId) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const rect = li.getBoundingClientRect();
        const dropBefore = e.clientY < rect.top + rect.height / 2;
        positionCategoryPlaceholder(li, dropBefore);
    });

    li.addEventListener('dragend', () => {
        resetCategoryDragState();
    });
}

function renderCategories(options = {}) {
    // 检查分类是否已经渲染过（通过检查是否有子元素）
    const isFirstRender = els.categoryList.children.length === 0;
    if (!categoryDragState.draggingId) {
        removeCategoryDragPlaceholder();
    }
    setupCategoryListDropzone();
    
    els.categoryList.innerHTML = '';
    
    // 填充书签模态框中的分类选择
    els.bookmarkCategory.innerHTML = '';

    appData.categories.forEach((cat, index) => {
        // 侧边栏列表
        const li = document.createElement('li');
        li.textContent = cat.name;
        li.dataset.id = cat.id;
        // 只在首次渲染且未跳过动画时播放动画
        if (!options.skipAnimation && isFirstRender) {
            li.style.animation = `slideInRight 0.4s ease-out ${index * 0.05 + 0.2}s backwards`; // Staggered animation
        } else {
            li.classList.add('no-animation');
        }
        
        if (cat.id === appData.activeCategory) {
            li.classList.add('active');
        }
        
        // 删除按钮 (只有当分类多于1个时才显示)
        if (appData.categories.length > 1) {
            const delBtn = document.createElement('span');
            delBtn.className = 'delete-cat';
            delBtn.textContent = '×';
            delBtn.title = '删除分类';
            delBtn.onclick = (e) => {
                e.stopPropagation();
                deleteCategory(cat.id);
            };
            li.appendChild(delBtn);
        }

        li.onclick = () => {
            if (li.dataset.dragActive === '1') {
                li.dataset.dragActive = '0';
                return;
            }
            // 切换分类时退出批量选择模式
            if (batchSelectState.enabled) {
                toggleBatchSelectMode(false);
            }
            // 切换分类时清除搜索
            clearBookmarkSearch();
            appData.activeCategory = cat.id;
            saveData();
            if (openFolderCategoryId && openFolderCategoryId !== cat.id) {
                closeFolderModal();
            }
            renderApp();
            if (isMobileLayout()) {
                closeMobileSidebar();
            }
        };
        // 右键菜单
        li.addEventListener('contextmenu', (e) => {
            e.preventDefault();
            e.stopPropagation();
            showCategoryContextMenu(cat.id, e.clientX, e.clientY);
        });
        setupCategoryDragHandlers(li, cat.id);
        els.categoryList.appendChild(li);

        // 模态框下拉选项
        const option = document.createElement('option');
        option.value = cat.id;
        option.textContent = cat.name;
        els.bookmarkCategory.appendChild(option);
    });
    if (!els.bookmarkModal.classList.contains('hidden')) {
        const { targetCategoryId, targetFolderId } = modalState;
        if (getBookmarkList(targetCategoryId, targetFolderId)) {
            els.bookmarkCategory.value = targetCategoryId;
        } else {
            modalState.targetCategoryId = null;
            modalState.targetFolderId = null;
            els.bookmarkCategory.selectedIndex = -1;
            updateCategoryFieldVisibility(false);
            showToast('原目标已失效，请重新选择分类');
        }
    }
}

function renderBookmarks(options = {}) {
    const currentCat = getActiveCategory();
    els.bookmarkGrid.innerHTML = '';
    if (!currentCat) return;
    ensureGridDropzone(els.bookmarkGrid, { categoryId: currentCat.id, folderId: null });
    renderBookmarkCollection(currentCat.bookmarks, els.bookmarkGrid, { categoryId: currentCat.id, folderId: null, skipAnimation: options.skipAnimation });
}

function renderBookmarkCollection(bookmarks, container, context = {}) {
    if (!container) return;
    const items = Array.isArray(bookmarks) ? bookmarks : [];

    // 尝试重用 DOM 节点进行排序，避免重新加载图标
    if (context.reorder) {
        const existingCards = Array.from(container.children).filter(el => el.classList.contains('bookmark-card'));
        const cardMap = new Map();
        existingCards.forEach(card => {
            if (card.dataset.id) cardMap.set(card.dataset.id, card);
        });

        // 检查是否所有新列表中的 ID 都在当前 DOM 中存在（且数量一致，忽略占位符）
        // 如果有新增或删除，则回退到全量渲染
        const allExist = items.every(bm => cardMap.has(bm.id));
        if (allExist && existingCards.length === items.length) {
            // 执行重排序
            items.forEach(bm => {
                const card = cardMap.get(bm.id);
                if (card) {
                    container.appendChild(card); // 移动到末尾，实现排序
                    if (context.skipAnimation) {
                        card.classList.add('no-animation');
                        // 强制重绘后移除类，以便下次动画生效？不，这里保持 no-animation 即可，下次交互会重置
                    }
                }
            });
            // 确保添加按钮在最后
            const addCard = container.querySelector('.add-bookmark-card');
            if (addCard) {
                container.appendChild(addCard);
            }
            return;
        }
    }

    container.innerHTML = '';
    
    // 如果正在拖拽的元素在容器内，将其暂时移到 body 以免被销毁，从而保持拖拽状态
    const draggingEl = document.querySelector('.bookmark-card.dragging');
    if (draggingEl && container.contains(draggingEl)) {
        document.body.appendChild(draggingEl);
    }

    items.forEach((bm, index) => {
        const card = createBookmarkCard(bm, { ...context, container });
        if (context.skipAnimation) {
            card.classList.add('no-animation');
        } else if (context.scope === 'folder') {
            // 仅在文件夹内保留波浪式动画
            card.style.animationDelay = `${index * 0.04}s`;
        }
        container.appendChild(card);
    });
    
    const addCard = createAddCard(context);
    if (context.skipAnimation) {
        addCard.classList.add('no-animation');
    } else if (context.scope === 'folder') {
        addCard.style.animationDelay = `${items.length * 0.04}s`;
    }
    container.appendChild(addCard);
}

function createAddCard(context = {}) {
    const addCard = document.createElement('div');
    addCard.className = 'add-bookmark-card';
    const inner = document.createElement('div');
    inner.className = 'add-card-inner';
    const label = document.createElement('span');
    label.textContent = '添加';
    const plus = document.createElement('span');
    plus.className = 'plus';
    plus.textContent = '+';
    inner.appendChild(plus);
    inner.appendChild(label);
    addCard.appendChild(inner);
    addCard.onclick = () => {
        openAddBookmarkModal({
            type: context.folderId ? 'link' : 'link',
            categoryId: context.categoryId || appData.activeCategory,
            folderId: context.folderId || null
        });
    };
    return addCard;
}

function createBookmarkCard(bm, context = {}) {
    const isFolder = bm.type === 'folder';
    const card = document.createElement('a');
    card.className = isFolder ? 'bookmark-card folder-card' : 'bookmark-card';
    card.dataset.id = bm.id;
    card.dataset.categoryId = context.categoryId || '';
    card.dataset.folderId = context.folderId || '';
    const href = isFolder ? '#' : normalizeUrlInput(bm.url);
    if (href) card.href = href;
    
    // 为 View Transitions API 设置唯一名称
    if (bm.id) {
        // 确保 ID 格式合法
        const safeId = bm.id.replace(/[^a-zA-Z0-9-_]/g, '');
        card.style.viewTransitionName = `bm-${safeId}`;
    }

    if (isFolder) {
        const grid = createFolderIconGrid(bm);
        card.appendChild(grid);
    } else {
        const img = document.createElement('img');
        img.className = 'bookmark-icon';
        img.src = resolveBookmarkIcon(bm);
        attachIconErrorHandler(img);
        card.appendChild(img);
    }

    const title = document.createElement('div');
    title.className = 'bookmark-title';
    title.textContent = bm.title;

    const actions = document.createElement('div');
    actions.className = 'card-actions';

    const editBtn = document.createElement('button');
    editBtn.className = 'action-btn edit';
    editBtn.innerHTML = '✎';
    editBtn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        openEditBookmarkModal(bm, context);
    };

    const delBtn = document.createElement('button');
    delBtn.className = 'action-btn delete';
    delBtn.innerHTML = '×';
    delBtn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        deleteBookmark(bm.id);
    };

    actions.appendChild(editBtn);
    actions.appendChild(delBtn);

    card.appendChild(title);
    card.appendChild(actions);

    if (isFolder) {
        card.addEventListener('click', (e) => {
            e.preventDefault();
            // 批量选择模式下的点击处理
            if (batchSelectState.enabled) {
                toggleBookmarkSelection(bm.id, card);
                return;
            }
            const anchorOptions = { anchorElement: card };
            if (openFolderId && document.startViewTransition) {
                document.startViewTransition(() => {
                    openFolderModal(bm.id, anchorOptions);
                });
            } else {
                openFolderModal(bm.id, anchorOptions);
            }
        });
    } else {
        // 普通书签的批量选择点击处理
        card.addEventListener('click', (e) => {
            if (batchSelectState.enabled) {
                e.preventDefault();
                toggleBookmarkSelection(bm.id, card);
            }
        });
    }

    setupBookmarkCardDrag(card, bm.id, {
        container: context.container || card.parentNode,
        categoryId: context.categoryId || appData.activeCategory,
        folderId: context.folderId || null
    });
    card.addEventListener('dragenter', () => {
        if (dragState.draggingId && isFolder) {
            card.classList.add('folder-drop-ready');
        }
    });
    card.addEventListener('dragleave', () => card.classList.remove('folder-drop-ready'));
    
    // 书签卡片右键菜单
    card.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        e.stopPropagation();
        showBookmarkContextMenu(bm, context, e.clientX, e.clientY, card);
    });

    // 触屏长按弹出操作菜单（替代 hover 显示的编辑/删除按钮）
    let touchLongPressTimer = null;
    let touchDidLongPress = false;
    let touchStartPos = null;

    card.addEventListener('touchstart', (e) => {
        touchDidLongPress = false;
        const touch = e.touches[0];
        touchStartPos = { x: touch.clientX, y: touch.clientY };
        touchLongPressTimer = setTimeout(() => {
            touchDidLongPress = true;
            touchLongPressTimer = null;
            // 触发震动反馈（如果支持）
            if (navigator.vibrate) navigator.vibrate(30);
            showBookmarkContextMenu(bm, context, touch.clientX, touch.clientY, card);
        }, TOUCH_LONGPRESS_MS);
    }, { passive: true });

    card.addEventListener('touchmove', (e) => {
        if (touchLongPressTimer && touchStartPos) {
            const touch = e.touches[0];
            const dx = touch.clientX - touchStartPos.x;
            const dy = touch.clientY - touchStartPos.y;
            // 移动超过 10px 取消长按
            if (Math.sqrt(dx * dx + dy * dy) > 10) {
                clearTimeout(touchLongPressTimer);
                touchLongPressTimer = null;
            }
        }
    }, { passive: true });

    card.addEventListener('touchend', (e) => {
        if (touchLongPressTimer) {
            clearTimeout(touchLongPressTimer);
            touchLongPressTimer = null;
        }
        // 如果刚执行了长按操作，阻止后续 click 事件触发导航
        if (touchDidLongPress) {
            e.preventDefault();
            touchDidLongPress = false;
        }
    });

    card.addEventListener('touchcancel', () => {
        if (touchLongPressTimer) {
            clearTimeout(touchLongPressTimer);
            touchLongPressTimer = null;
        }
        touchDidLongPress = false;
    });
    
    return card;
}

async function openFolderModal(folderBookmark, options = {}) {
    if (!els.folderModal || !els.folderContent) return;
    const folderId = typeof folderBookmark === 'string' ? folderBookmark : folderBookmark?.id;
    if (!folderId) return;
    
    // 打开文件夹时，如果在不同层级则退出批量选择模式
    if (batchSelectState.enabled && batchSelectState.folderId !== folderId) {
        toggleBatchSelectMode(false);
    }
    
    try {
        const loc = findBookmarkLocation(folderId);
        if (!loc || loc.bookmark.type !== 'folder') {
            console.warn('找不到文件夹或类型不匹配:', folderId);
            return;
        }
        const anchorElement = options.anchorElement || findBookmarkCardElement(folderId);
        const anchorRect = options.anchorRect || anchorElement?.getBoundingClientRect() || resolveFolderAnchorRect(folderId);
        rememberFolderAnchor(folderId, anchorElement, anchorRect);
        openFolderId = loc.bookmark.id;
        openFolderCategoryId = loc.categoryId;
        els.folderModalTitle.textContent = loc.bookmark.title || '文件夹';
        updateFolderModalButton(loc);
        renderFolderContent(loc.bookmark.id, loc.categoryId);
        await animateModalVisibility(els.folderModal, { open: true, anchorRect });
    } catch (error) {
        console.error('打开文件夹失败', error);
        // 确保在出错时清理状态
        openFolderId = null;
        openFolderCategoryId = null;
    }
}

function renderFolderContent(folderId, fallbackCategoryId, options = {}) {
    if (!els.folderContent || !folderId) return;
    const loc = findBookmarkLocation(folderId);
    if (!loc || loc.bookmark.type !== 'folder') return;
    const categoryId = loc.categoryId || fallbackCategoryId || appData.activeCategory;
    const folderBookmark = loc.bookmark;
    ensureGridDropzone(els.folderContent, { categoryId, folderId: folderBookmark.id });
    renderBookmarkCollection(folderBookmark.children || [], els.folderContent, {
        categoryId,
        folderId: folderBookmark.id,
        scope: 'folder',
        ...options
    });
}

function refreshOpenFolderView(options = {}) {
    if (!openFolderId || !els.folderModal || els.folderModal.classList.contains('hidden')) return;
    const loc = findBookmarkLocation(openFolderId);
    if (!loc || loc.bookmark.type !== 'folder') {
        closeFolderModal();
        return;
    }
    openFolderCategoryId = loc.categoryId;
    els.folderModalTitle.textContent = loc.bookmark.title || '文件夹';
    updateFolderModalButton(loc);
    renderFolderContent(loc.bookmark.id, loc.categoryId, options);
}

function updateFolderModalButton(loc) {
    if (!els.closeFolderBtn) return;
    if (loc && loc.parentFolderId) {
        els.closeFolderBtn.textContent = '返回';
    } else {
        els.closeFolderBtn.textContent = '关闭';
    }
}

function closeFolderModal() {
    if (!els.folderModal || els.folderModal.classList.contains('hidden')) {
        // 已经关闭，直接返回 resolved Promise
        openFolderId = null;
        openFolderCategoryId = null;
        return Promise.resolve();
    }
    const anchorRect = resolveFolderAnchorRect(openFolderId);
    return animateModalVisibility(els.folderModal, {
        open: false,
        anchorRect,
        onHidden: () => {
            openFolderId = null;
            openFolderCategoryId = null;
        }
    });
}

function attachIconErrorHandler(imgElement) {
    imgElement.onerror = () => {
        imgElement.onerror = null;
        // Track broken persisted asset references so audit knows they're not really cached
        const failedSrc = imgElement.src || '';
        const assetMatch = failedSrc.match(/\/assets\/([0-9a-f]{32})/i);
        if (assetMatch) {
            _brokenAssetIds.add(assetMatch[1]);
        }
        imgElement.src = 'icons/default.svg';
    };
}

function createFolderIconGrid(folderBookmark) {
    const grid = document.createElement('div');
    grid.className = 'folder-icon-grid';
    const children = Array.isArray(folderBookmark.children) ? folderBookmark.children.slice(0, 4) : [];
    if (!children.length) {
        const placeholder = document.createElement('div');
        placeholder.className = 'folder-icon-placeholder';
        placeholder.textContent = '📂';
        grid.appendChild(placeholder);
        return grid;
    }
    children.forEach(child => {
        const cell = document.createElement('div');
        cell.className = 'folder-icon-cell';
        const img = document.createElement('img');
        img.src = resolveBookmarkIcon(child);
        attachIconErrorHandler(img);
        cell.appendChild(img);
        grid.appendChild(cell);
    });
    return grid;
}

function getDragPlaceholder() {
    if (!dragState.placeholder) {
        const ph = document.createElement('div');
        ph.className = 'bookmark-placeholder';
        dragState.placeholder = ph;
    }
    return dragState.placeholder;
}

function removeDragPlaceholder() {
    if (dragState.placeholder && dragState.placeholder.parentNode) {
        dragState.placeholder.parentNode.removeChild(dragState.placeholder);
    }
    dragState.lastPlaceholderTargetId = null;
    dragState.lastPlaceholderBefore = null;
    dragState.lastPlaceholderContainer = null;
    dragState.lastPlaceholderMoveTs = 0;
    dragState.mergeLockTargetId = null;
    dragState.mergeLockUntil = 0;
}

function positionPlaceholderNearCard(card, dropBefore = true) {
    if (dragState.mergeIntent || (dragState.mergeLockTargetId && performance.now() < dragState.mergeLockUntil)) return;
    const placeholder = getDragPlaceholder();
    const parent = card.parentNode;
    if (!parent) return;
    const now = performance.now();
    if (now - dragState.lastPlaceholderMoveTs < 80) return;
    if (
        dragState.lastPlaceholderContainer === parent &&
        dragState.lastPlaceholderTargetId === card.dataset.id &&
        dragState.lastPlaceholderBefore === dropBefore
    ) {
        return;
    }
    const referenceNode = dropBefore ? card : card.nextSibling;
    if (referenceNode === placeholder) return;
    const beforeRects = captureGridPositions(parent);
    parent.insertBefore(placeholder, referenceNode);
    animateGridShift(parent, beforeRects);
    dragState.lastPlaceholderContainer = parent;
    dragState.lastPlaceholderTargetId = card.dataset.id || null;
    dragState.lastPlaceholderBefore = dropBefore;
    dragState.lastPlaceholderMoveTs = now;
}

function positionPlaceholderAtEnd(container) {
    if (dragState.mergeIntent || (dragState.mergeLockTargetId && performance.now() < dragState.mergeLockUntil)) return;
    const placeholder = getDragPlaceholder();
    if (!container) return;
    const now = performance.now();
    if (now - dragState.lastPlaceholderMoveTs < 80) return;
    if (
        dragState.lastPlaceholderContainer === container &&
        dragState.lastPlaceholderTargetId === '__end' &&
        dragState.lastPlaceholderBefore === false
    ) {
        return;
    }
    const addBtn = container.querySelector('.add-bookmark-card');
    if (addBtn) {
        if (placeholder.nextSibling === addBtn && placeholder.parentNode === container) return;
        const beforeRects = captureGridPositions(container);
        container.insertBefore(placeholder, addBtn);
        animateGridShift(container, beforeRects);
    } else {
        if (placeholder.parentNode === container && placeholder.nextSibling === null) return;
        const beforeRects = captureGridPositions(container);
        container.appendChild(placeholder);
        animateGridShift(container, beforeRects);
    }
    dragState.lastPlaceholderContainer = container;
    dragState.lastPlaceholderTargetId = '__end';
    dragState.lastPlaceholderBefore = false;
    dragState.lastPlaceholderMoveTs = now;
}

function computeInsertIndexFromPlaceholder(container) {
    if (!container || !dragState.placeholder || !dragState.placeholder.parentNode) return -1;
    let index = 0;
    const children = Array.from(container.children);
    for (const child of children) {
        if (child === dragState.placeholder) {
            return index;
        }
        // 忽略正在拖拽的元素，因为它即将被移除，不应占用索引位置
        if (child.classList.contains('bookmark-card') && !child.classList.contains('dragging')) {
            index += 1;
        }
    }
    return -1;
}

function computeDropSide(rect, clientX, targetId) {
    const mid = rect.left + rect.width / 2;
    const hysteresis = rect.width * 0.2; // 加大滞后，避免中心附近抖动
    if (dragState.lastPlaceholderTargetId === targetId) {
        if (dragState.lastPlaceholderBefore) {
            return clientX < mid + hysteresis;
        }
        return clientX < mid - hysteresis;
    }
    return clientX < mid;
}

function captureGridPositions(container) {
    if (!container) return null;
    const map = new Map();
    Array.from(container.children).forEach(child => {
        const isCard = child.classList && (child.classList.contains('bookmark-card') || child.classList.contains('add-bookmark-card'));
        const isPlaceholder = child.classList && child.classList.contains('bookmark-placeholder');
        if (!isCard || isPlaceholder || child.classList.contains('dragging')) return;
        map.set(child, child.getBoundingClientRect());
    });
    return map;
}

// 使用轻量级 FLIP 动画，让占位符移动时邻居看起来被挤开”
function animateGridShift(container, beforeRects) {
    if (!container || !beforeRects) return;
    const animated = [];
    beforeRects.forEach((prev, el) => {
        if (!el || !el.isConnected) return;
        const now = el.getBoundingClientRect();
        const dx = prev.left - now.left;
        const dy = prev.top - now.top;
        if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
        el.style.transition = 'none';
        el.style.transform = `translate(${dx}px, ${dy}px)`;
        animated.push(el);
        requestAnimationFrame(() => {
            el.style.transition = 'transform 260ms cubic-bezier(0.25, 0.8, 0.25, 1)';
            el.style.transform = 'translate(0, 0)';
        });
    });
    if (!animated.length) return;
    setTimeout(() => {
        animated.forEach(el => {
            if (!el || !el.isConnected) return;
            if (el.style.transition === 'transform 260ms cubic-bezier(0.25, 0.8, 0.25, 1)') {
                el.style.transition = '';
            }
            if (el.style.transform === 'translate(0, 0)') {
                el.style.transform = '';
            }
        });
    }, 330);
}

function findClosestCardInGrid(container, x, y) {
    const cards = Array.from(container.querySelectorAll('.bookmark-card:not(.dragging)'));
    if (!cards.length) return null;

    let closest = null;
    let minDistance = Infinity;

    for (const card of cards) {
        const rect = card.getBoundingClientRect();
        const cx = rect.left + rect.width / 2;
        const cy = rect.top + rect.height / 2;
        const dist = Math.hypot(x - cx, y - cy);
        
        if (dist < minDistance) {
            minDistance = dist;
            closest = card;
        }
    }

    if (closest) {
        const rect = closest.getBoundingClientRect();
        const dropBefore = computeDropSide(rect, x, closest.dataset.id || null);
        return { card: closest, dropBefore };
    }
    return null;
}

function ensureGridDropzone(container, context = {}) {
    if (!container) return;
    container.dataset.categoryId = context.categoryId || '';
    container.dataset.folderId = context.folderId || '';
    if (container.dataset.dropSetup === '1') return;
    container.addEventListener('dragover', (e) => {
        if (!dragState.draggingId) return;
        dragState.activeContainer = container;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        if (dragState.mergeLockTargetId && performance.now() < dragState.mergeLockUntil) return;
        
        if (dragState.placeholder && (e.target === dragState.placeholder || dragState.placeholder.contains(e.target))) return;

        const targetCard = e.target.closest('.bookmark-card');
        if (targetCard && targetCard.parentNode === container) {
            const rect = targetCard.getBoundingClientRect();
            // Grid 布局中，基于 X 轴中点判断插入位置更符合直觉
            const dropBefore = computeDropSide(rect, e.clientX, targetCard.dataset.id || null);
            positionPlaceholderNearCard(targetCard, dropBefore);
        } else {
            const closest = findClosestCardInGrid(container, e.clientX, e.clientY);
            if (closest) {
                positionPlaceholderNearCard(closest.card, closest.dropBefore);
            } else {
                positionPlaceholderAtEnd(container);
            }
        }
    });
    container.addEventListener('drop', (e) => handleGridDrop(e, container));
    container.dataset.dropSetup = '1';
}

function handleGridDrop(event, container) {
    event.preventDefault();
    if (!dragState.draggingId) return;
    if (dragState.dropHandled) {
        removeDragPlaceholder();
        return;
    }
    dragState.dropHandled = true;
    const targetCategoryId = (container && container.dataset.categoryId) || appData.activeCategory;
    const targetFolderId = (container && container.dataset.folderId) || null;
    const draggingLoc = findBookmarkLocation(dragState.draggingId);
    
    // 移除对文件夹内排序文件夹的限制
    /*
    if (draggingLoc && draggingLoc.bookmark && draggingLoc.bookmark.type === 'folder' && targetFolderId) {
        removeDragPlaceholder();
        return;
    }
    */

    const insertIndex = computeInsertIndexFromPlaceholder(container);
    if (insertIndex >= 0) {
        moveBookmarkTo(dragState.draggingId, targetCategoryId, targetFolderId || null, insertIndex);
    }
    removeDragPlaceholder();
}

function resetBookmarkDragState() {
    dragState.draggingId = null;
    dragState.sourceCategoryId = null;
    dragState.sourceFolderId = null;
    dragState.activeContainer = null;
    dragState.hoverTargetId = null;
    dragState.hoverStartTs = 0;
    dragState.mergeIntent = false;
    dragState.dropHandled = false;
    removeDragPlaceholder();
}

function setupBookmarkCardDrag(card, bookmarkId, context = {}) {
    let longPressTimerId = null;
    
    const clearLongPress = () => {
        if (longPressTimerId) {
            clearTimeout(longPressTimerId);
            longPressTimerId = null;
        }
        card.classList.remove('drag-ready');
        if (!card.classList.contains('dragging')) {
            card.draggable = false;
        }
    };

    const startLongPress = (event) => {
        if (!shouldEnableDragByPointerType(event.pointerType)) {
            return;
        }
        // 批量选择模式下禁用拖拽
        if (batchSelectState.enabled) {
            return;
        }
        if ((event.pointerType === 'mouse' && event.button !== 0) || event.target.closest('.action-btn')) {
            return;
        }
        clearLongPress();
        longPressTimerId = setTimeout(() => {
            card.draggable = true;
            card.classList.add('drag-ready');
        }, DRAG_LONG_PRESS_MS);
    };

    card.addEventListener('pointerdown', startLongPress);
    card.addEventListener('pointerup', clearLongPress);
    card.addEventListener('pointerleave', clearLongPress);
    card.addEventListener('pointercancel', clearLongPress);

    card.addEventListener('dragstart', (e) => {
        if (!card.draggable) {
            e.preventDefault();
            return;
        }
        dragState.draggingId = bookmarkId;
        dragState.sourceCategoryId = context.categoryId || appData.activeCategory;
        dragState.sourceFolderId = context.folderId || null;
        dragState.activeContainer = context.container || card.parentNode;
        dragState.hoverTargetId = null;
        dragState.hoverStartTs = 0;
        dragState.mergeIntent = false;
        dragState.dropHandled = false;
        dragState.lastPlaceholderTargetId = null;
        dragState.lastPlaceholderBefore = null;
        dragState.lastPlaceholderContainer = null;
        dragState.mergeLockTargetId = null;
        dragState.mergeLockUntil = 0;
        dragState.lastPosition = { x: e.clientX, y: e.clientY };
        card.dataset.dragActive = '1';
        card.classList.add('dragging');
        
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', bookmarkId);

        // Move DOM manipulation to setTimeout to avoid interfering with drag start / drag image
        setTimeout(() => {
            card.classList.add('invisible-drag-source');
            // place a placeholder right after the dragged card to avoid layout jump
            if (card.parentNode) {
                const placeholder = getDragPlaceholder();
                card.parentNode.insertBefore(placeholder, card.nextSibling);
            }
        }, 0);
    });

    card.addEventListener('dragover', (e) => {
        if (!dragState.draggingId) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        dragState.activeContainer = card.parentNode;
        updateHoverState(e, card);
        if (!dragState.mergeIntent) {
            const rect = card.getBoundingClientRect();
            // Grid 布局中，基于 X 轴中点判断插入位置更符合直觉
            const dropBefore = computeDropSide(rect, e.clientX, card.dataset.id || null);
            positionPlaceholderNearCard(card, dropBefore);
        }
    });

    card.addEventListener('drop', (e) => handleBookmarkDrop(e, bookmarkId, card, context));

    card.addEventListener('dragleave', () => {
        card.classList.remove('folder-drop-ready');
        if (card.dataset.id === dragState.hoverTargetId) {
            dragState.hoverTargetId = null;
            dragState.hoverStartTs = 0;
            dragState.mergeIntent = false;
            dragState.mergeLockTargetId = null;
            dragState.mergeLockUntil = 0;
        }
    });

    card.addEventListener('dragend', () => {
        resetBookmarkDragState();
        card.dataset.dragActive = '0';
        card.classList.remove('dragging', 'drag-ready', 'invisible-drag-source');
        card.draggable = false;
        document.querySelectorAll('.folder-drop-ready').forEach(el => el.classList.remove('folder-drop-ready'));
        
        // 清理可能被移到 body 的拖拽元素
        if (card.parentNode === document.body) {
            // 不直接移除，让下一次渲染自然清理
            card.style.display = 'none';
        }
    });

    card.addEventListener('click', (e) => {
        if (card.dataset.dragActive === '1') {
            e.preventDefault();
            card.dataset.dragActive = '0';
        }
    });
}

function isDescendant(ancestorId, descendantId) {
    if (ancestorId === descendantId) return true;
    const loc = findBookmarkLocation(descendantId);
    if (!loc) return false;
    let current = loc.parentFolderId;
    while (current) {
        if (current === ancestorId) return true;
        const parentLoc = findBookmarkLocation(current);
        current = parentLoc ? parentLoc.parentFolderId : null;
    }
    return false;
}

function handleBookmarkDrop(event, targetBookmarkId, card, context = {}) {
    event.preventDefault();
    event.stopPropagation();
    const draggingId = dragState.draggingId;
    if (!draggingId || draggingId === targetBookmarkId) return;
    if (dragState.dropHandled) return;
    dragState.dropHandled = true;
    const targetLoc = findBookmarkLocation(targetBookmarkId);
    const draggingLoc = findBookmarkLocation(draggingId);
    if (!targetLoc || !draggingLoc) return;
    const targetBookmark = targetLoc.bookmark;
    const container = context.container || card?.parentNode || dragState.activeContainer;
    const dropCategoryId = (container && container.dataset.categoryId) || context.categoryId || targetLoc.categoryId || appData.activeCategory;
    const dropFolderId = (container && container.dataset.folderId) || context.folderId || targetLoc.parentFolderId || null;
    const canCreateFolderHere = true;

    if (dragState.mergeIntent && targetBookmark.id !== draggingId && targetBookmark.type !== 'folder' && canCreateFolderHere) {
        const newFolder = createFolderFromPair(targetLoc, draggingLoc);
        removeDragPlaceholder();
        if (newFolder) {
            openFolderModal(newFolder.id);
        }
        return;
    }

    if (targetBookmark.type === 'folder' && targetBookmark.id !== draggingId) {
        if (isDescendant(draggingId, targetBookmark.id)) {
            removeDragPlaceholder();
            return;
        }
        const moved = moveBookmarkIntoFolder(draggingId, targetBookmark.id);
        removeDragPlaceholder();
        if (moved) {
            openFolderModal(targetBookmark.id);
        }
        return;
    }

    if (canCreateFolderHere && shouldCreateFolder(event, card) && targetBookmark.type !== 'folder') {
        const newFolder = createFolderFromPair(targetLoc, draggingLoc);
        removeDragPlaceholder();
        if (newFolder) {
            openFolderModal(newFolder.id);
        }
        return;
    }

    if (dropFolderId && draggingLoc.bookmark.type === 'folder') {
        // Allow nesting, but check for circular dependency
        if (isDescendant(draggingId, dropFolderId)) {
            removeDragPlaceholder();
            return;
        }
    }

    const placeholderIndex = computeInsertIndexFromPlaceholder(container);
    if (placeholderIndex >= 0) {
        moveBookmarkTo(draggingId, dropCategoryId, dropFolderId || null, placeholderIndex);
    } else {
        // 如果找不到占位符（例如快速拖动导致），默认添加到列表末尾
        // 修复了此前引用不存在的 'card' 变量导致的崩溃问题
        const targetList = getBookmarkList(dropCategoryId, dropFolderId);
        const insertIndex = targetList ? targetList.length : 0;
        moveBookmarkTo(draggingId, dropCategoryId, dropFolderId || null, insertIndex);
    }
    removeDragPlaceholder();
}

function isFolderHoverZone(event, card, paddingRatio = 0.28) {
    if (!card || !event) return false;
    const rect = card.getBoundingClientRect();
    const padX = rect.width * paddingRatio;
    const padY = rect.height * paddingRatio;
    const insideX = event.clientX > rect.left + padX && event.clientX < rect.right - padX;
    const insideY = event.clientY > rect.top + padY && event.clientY < rect.bottom - padY;
    return insideX && insideY;
}

function updateHoverState(event, card) {
    if (!card || !dragState.draggingId) return;
    const targetId = card.dataset.id;
    if (!targetId || targetId === dragState.draggingId) {
        dragState.mergeIntent = false;
        card.classList.remove('folder-drop-ready');
        dragState.hoverTargetId = null;
        dragState.hoverStartTs = 0;
        dragState.mergeLockTargetId = null;
        dragState.mergeLockUntil = 0;
        return;
    }
    const now = performance.now();
    const lockActive = dragState.mergeLockTargetId === targetId && now < dragState.mergeLockUntil;
    if (lockActive) {
        dragState.mergeIntent = true;
        card.classList.add('folder-drop-ready');
        removeDragPlaceholder();
        return;
    }
    const isCenter = isFolderHoverZone(event, card, 0.34);
    if (dragState.hoverTargetId !== targetId) {
        dragState.hoverTargetId = targetId;
        dragState.hoverStartTs = now;
        dragState.mergeIntent = false;
        dragState.mergeLockTargetId = null;
        dragState.mergeLockUntil = 0;
        dragState.lastPlaceholderMoveTs = 0; // 重新计时，避免在新目标上立即抖动
    }
    const dwellMs = now - dragState.hoverStartTs;
    dragState.mergeIntent = isCenter && dwellMs >= 120;
    if (dragState.mergeIntent) {
        card.classList.add('folder-drop-ready');
        removeDragPlaceholder();
        dragState.mergeLockTargetId = targetId;
        dragState.mergeLockUntil = now + 220;
    } else {
        card.classList.remove('folder-drop-ready');
    }
}

function shouldCreateFolder(event, card) {
    if (!card) return false;
    return isFolderHoverZone(event, card, 0.28);
}

function createFolderFromPair(targetLoc, draggingLoc) {
    if (!targetLoc || !draggingLoc) return null;
    if (isDescendant(targetLoc.bookmark.id, draggingLoc.bookmark.id) ||
        !canPlaceBookmark(targetLoc.bookmark, targetLoc.parentFolderId, 1) ||
        !canPlaceBookmark(draggingLoc.bookmark, targetLoc.parentFolderId, 1)) return null;

    const targetList = getBookmarkList(targetLoc.categoryId, targetLoc.parentFolderId);
    if (!targetList) return null;
    let insertIndex = targetLoc.index;
    if (draggingLoc.categoryId === targetLoc.categoryId && draggingLoc.parentFolderId === targetLoc.parentFolderId && draggingLoc.index < targetLoc.index) {
        insertIndex -= 1;
    }
    const removedTarget = removeBookmarkById(targetLoc.bookmark.id);
    const removedDragging = removeBookmarkById(draggingLoc.bookmark.id);
    const children = [];
    if (removedTarget?.bookmark) children.push(removedTarget.bookmark);
    if (removedDragging?.bookmark) children.push(removedDragging.bookmark);
    if (children.length < 2) return null;
    const folderTitle = targetLoc.bookmark.title || '新建文件夹';
    const folderBookmark = {
        id: generateId('folder'),
        title: folderTitle,
        type: 'folder',
        url: '#',
        iconType: 'custom',
        icon: targetLoc.bookmark.icon || 'icons/default.svg',
        children
    };
    normalizeFolderChildTitles(folderTitle, folderBookmark.children);
    insertBookmarkToList(targetList, Math.max(0, insertIndex), folderBookmark);
    // 拖拽创建文件夹是重要操作，立即保存
    saveData({ immediate: true });
    renderApp({ skipAnimation: true });
    refreshOpenFolderView({ skipAnimation: true });
    return folderBookmark;
}

function moveBookmarkIntoFolder(bookmarkId, folderId) {
    const folderLoc = findBookmarkLocation(folderId);
    if (!folderLoc || folderLoc.bookmark.type !== 'folder') return false;

    const sourceLoc = findBookmarkLocation(bookmarkId);
    if (!sourceLoc || sourceLoc.parentFolderId === folderId || !canPlaceBookmark(sourceLoc.bookmark, folderId)) return false;

    const removal = removeBookmarkById(bookmarkId);
    if (!removal) return false;
    folderLoc.bookmark.children = Array.isArray(folderLoc.bookmark.children) ? folderLoc.bookmark.children : [];
    insertBookmarkToList(folderLoc.bookmark.children, folderLoc.bookmark.children.length, removal.bookmark);
    
    if (removal.parentFolderId && removal.parentFolderId !== folderId) {
        checkAndRemoveEmptyFolder(removal.parentFolderId, removal.categoryId);
    }

    normalizeFolderChildTitles(folderLoc.bookmark.title, folderLoc.bookmark.children);
    // 移动书签到文件夹是重要操作，立即保存
    saveData({ immediate: true });
    renderApp({ skipAnimation: true });
    refreshOpenFolderView({ skipAnimation: true });
    return true;
}

function bindFolderExitDropzone() {
    if (els.folderModal) {
        const contentEl = els.folderModal.querySelector('.modal-content');
        els.folderModal.addEventListener('dragover', (e) => {
            if (!dragState.draggingId) return;
            if (contentEl && contentEl.contains(e.target)) return;
            e.preventDefault();
        });
        els.folderModal.addEventListener('drop', (e) => {
            if (!dragState.draggingId) return;
            if (contentEl && contentEl.contains(e.target)) return;
            e.preventDefault();
            // 暂时禁用拖拽到遮罩层移出文件夹的功能，防止误触导致图标掉出去”
            /*
            if (openFolderCategoryId) {
                moveBookmarkTo(dragState.draggingId, openFolderCategoryId, null);
                removeDragPlaceholder();
            }
            */
        });
    }
}
// --- 业务逻辑 ---

// --- 右键菜单 ---
function showCategoryContextMenu(categoryId, x, y) {
    // 移除已有的所有右键菜单
    hideCategoryContextMenu();
    hideBookmarkContextMenu();
    hideGridContextMenu();
    hideBatchMoveMenu();
    
    const cat = getCategoryById(categoryId);
    if (!cat) return;
    
    const menu = document.createElement('div');
    menu.className = 'context-menu';
    menu.id = 'categoryContextMenu';
    
    // 重命名选项
    const renameItem = document.createElement('div');
    renameItem.className = 'context-menu-item';
    renameItem.innerHTML = '<span class="context-menu-icon">✎</span>重命名';
    renameItem.onclick = () => {
        hideCategoryContextMenu();
        enableCategoryRename(categoryId);
    };
    menu.appendChild(renameItem);
    
    // 删除选项（只有多于一个分类时才显示）
    if (appData.categories.length > 1) {
        const deleteItem = document.createElement('div');
        deleteItem.className = 'context-menu-item danger';
        deleteItem.innerHTML = '<span class="context-menu-icon">×</span>删除分类';
        deleteItem.onclick = () => {
            hideCategoryContextMenu();
            deleteCategory(categoryId);
        };
        menu.appendChild(deleteItem);
    }
    
    document.body.appendChild(menu);
    
    // 调整菜单位置，确保不超出屏幕
    adjustMenuPosition(menu, x, y);
    
    // 点击其他位置关闭菜单
    setTimeout(() => {
        addCategoryContextMenuListeners();
    }, 0);
}

// 分类右键菜单事件监听器管理
let categoryContextMenuClickHandler = null;
let categoryContextMenuContextHandler = null;

function addCategoryContextMenuListeners() {
    removeCategoryContextMenuListeners();
    categoryContextMenuClickHandler = (e) => {
        const menu = document.getElementById('categoryContextMenu');
        if (menu && !menu.contains(e.target)) {
            hideCategoryContextMenu();
        }
    };
    categoryContextMenuContextHandler = (e) => {
        const menu = document.getElementById('categoryContextMenu');
        if (menu && !menu.contains(e.target)) {
            hideCategoryContextMenu();
        }
    };
    document.addEventListener('click', categoryContextMenuClickHandler);
    document.addEventListener('contextmenu', categoryContextMenuContextHandler);
}

function removeCategoryContextMenuListeners() {
    if (categoryContextMenuClickHandler) {
        document.removeEventListener('click', categoryContextMenuClickHandler);
        categoryContextMenuClickHandler = null;
    }
    if (categoryContextMenuContextHandler) {
        document.removeEventListener('contextmenu', categoryContextMenuContextHandler);
        categoryContextMenuContextHandler = null;
    }
}

function hideCategoryContextMenu() {
    removeCategoryContextMenuListeners();
    const menu = document.getElementById('categoryContextMenu');
    if (menu) {
        menu.remove();
    }
}

function enableCategoryRename(categoryId) {
    const cat = getCategoryById(categoryId);
    if (!cat) return;
    
    const li = els.categoryList.querySelector(`li[data-id="${escapeForSelector(categoryId)}"]`);
    if (!li) return;
    
    const currentName = cat.name;
    const delBtn = li.querySelector('.delete-cat');
    
    // 隐藏删除按钮
    if (delBtn) {
        delBtn.style.display = 'none';
    }
    
    // 清空 li 内容，创建输入框
    li.textContent = '';
    
    const input = document.createElement('input');
    input.type = 'text';
    input.value = currentName;
    input.className = 'category-rename-input';
    li.appendChild(input);
    
    // 恢复删除按钮节点（隐藏状态）
    if (delBtn) {
        li.appendChild(delBtn);
    }
    
    input.focus();
    input.select();
    
    const save = () => {
        const newName = input.value.trim();
        if (!importing && newName && newName !== currentName) {
            cat.name = newName;
            // 重命名是用户主动操作，立即保存
            saveData({ immediate: true });
        }
        cleanup();
        renderCategories({ skipAnimation: true });
    };
    
    const cleanup = () => {
        input.removeEventListener('blur', save);
        input.removeEventListener('keydown', handleKeydown);
    };
    
    const handleKeydown = (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            save();
        } else if (e.key === 'Escape') {
            cleanup();
            renderCategories({ skipAnimation: true });
        }
    };
    
    input.addEventListener('blur', save);
    input.addEventListener('keydown', handleKeydown);
}

// 通用菜单位置调整函数，确保菜单不超出屏幕边界
// 智能决定菜单的展开方向：优先向右下展开，空间不足时向反方向展开
function adjustMenuPosition(menu, x, y) {
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const padding = 8;
    
    // 先临时设置位置以获取真实尺寸（不要立即限制maxHeight，让它先按自然高度渲染）
    menu.style.left = '0px';
    menu.style.top = '0px';
    menu.style.visibility = 'hidden';
    
    // 强制重排以获取准确尺寸
    const menuRect = menu.getBoundingClientRect();
    let menuWidth = menuRect.width;
    let menuHeight = menuRect.height;
    
    menu.style.visibility = '';
    
    // 计算可用的最大尺寸
    const maxWidth = viewportWidth - padding * 2;
    const maxHeight = viewportHeight - padding * 2;
    
    // 如果菜单超出视口，则限制其尺寸
    if (menuWidth > maxWidth) {
        menu.style.maxWidth = `${maxWidth}px`;
        menuWidth = maxWidth;
    }
    if (menuHeight > maxHeight) {
        menu.style.maxHeight = `${maxHeight}px`;
        menu.style.overflowY = 'auto';
        menuHeight = maxHeight;
    }
    
    let finalX, finalY;
    
    // 水平方向：计算右侧和左侧的可用空间
    const spaceRight = viewportWidth - x - padding;
    const spaceLeft = x - padding;
    
    if (menuWidth <= spaceRight) {
        // 右侧空间足够，向右展开
        finalX = x;
    } else if (menuWidth <= spaceLeft) {
        // 右侧不够但左侧够，向左展开
        finalX = x - menuWidth;
    } else {
        // 两侧都不够，靠近空间大的一侧并贴边
        if (spaceRight >= spaceLeft) {
            finalX = viewportWidth - menuWidth - padding;
        } else {
            finalX = padding;
        }
    }
    
    // 垂直方向：计算下方和上方的可用空间
    const spaceBottom = viewportHeight - y - padding;
    const spaceTop = y - padding;
    
    if (menuHeight <= spaceBottom) {
        // 下方空间足够，向下展开
        finalY = y;
    } else if (menuHeight <= spaceTop) {
        // 下方不够但上方够，向上展开
        finalY = y - menuHeight;
    } else {
        // 上下空间都不够放置完整菜单
        // 将菜单放在空间较大的一侧，并确保不超出边界
        if (spaceBottom >= spaceTop) {
            // 下方空间更大，从点击位置向下展开，但限制高度
            finalY = y;
            const availableHeight = viewportHeight - y - padding;
            if (menuHeight > availableHeight) {
                menu.style.maxHeight = `${availableHeight}px`;
                menu.style.overflowY = 'auto';
            }
        } else {
            // 上方空间更大，从顶部开始，向下延伸到点击位置
            finalY = padding;
            const availableHeight = y - padding;
            if (menuHeight > availableHeight) {
                menu.style.maxHeight = `${availableHeight}px`;
                menu.style.overflowY = 'auto';
            }
        }
    }
    
    // 最终边界检查，确保不会出现负值或超出视口
    finalX = Math.max(padding, finalX);
    finalY = Math.max(padding, finalY);
    
    // 确保菜单右边和下边不超出
    if (finalX + menuWidth > viewportWidth - padding) {
        finalX = viewportWidth - menuWidth - padding;
    }
    if (finalY + menuHeight > viewportHeight - padding) {
        finalY = viewportHeight - menuHeight - padding;
    }
    
    // 再次确保不为负
    finalX = Math.max(padding, finalX);
    finalY = Math.max(padding, finalY);
    
    menu.style.left = `${finalX}px`;
    menu.style.top = `${finalY}px`;
}

// --- 批量选择相关函数 ---
function toggleBatchSelectMode(enable = !batchSelectState.enabled) {
    batchSelectState.enabled = enable;
    if (!enable) {
        clearBatchSelection();
    }
    updateBatchSelectUI();
}

function clearBatchSelection() {
    batchSelectState.selectedIds.clear();
    batchSelectState.categoryId = null;
    batchSelectState.folderId = null;
    document.querySelectorAll('.bookmark-card.batch-selected').forEach(card => {
        card.classList.remove('batch-selected');
    });
    updateBatchStatusBar();
}

function toggleBookmarkSelection(bookmarkId, card) {
    if (!batchSelectState.enabled) return;
    
    const loc = findBookmarkLocation(bookmarkId);
    if (!loc) return;
    
    // 确保只能选择同一层级的书签
    if (batchSelectState.selectedIds.size > 0) {
        if (batchSelectState.categoryId !== loc.categoryId || 
            batchSelectState.folderId !== loc.parentFolderId) {
            // 不同层级，先清除之前的选择
            clearBatchSelection();
        }
    }
    
    if (batchSelectState.selectedIds.has(bookmarkId)) {
        batchSelectState.selectedIds.delete(bookmarkId);
        card.classList.remove('batch-selected');
    } else {
        batchSelectState.selectedIds.add(bookmarkId);
        batchSelectState.categoryId = loc.categoryId;
        batchSelectState.folderId = loc.parentFolderId;
        card.classList.add('batch-selected');
    }
    
    updateBatchStatusBar();
}

function updateBatchSelectUI() {
    const container = document.querySelector('.container');
    if (batchSelectState.enabled) {
        container.classList.add('batch-select-mode');
        document.body.classList.add('batch-select-active');
        showBatchStatusBar();
    } else {
        container.classList.remove('batch-select-mode');
        document.body.classList.remove('batch-select-active');
        hideBatchStatusBar();
    }
    
    // 更新所有卡片的选择状态（包括文件夹模态框内的）
    document.querySelectorAll('.bookmark-card').forEach(card => {
        if (batchSelectState.enabled) {
            card.classList.add('batch-selectable');
        } else {
            card.classList.remove('batch-selectable', 'batch-selected');
        }
    });
}

function showBatchStatusBar() {
    let bar = document.getElementById('batchStatusBar');
    if (!bar) {
        bar = createBatchStatusBar();
        document.body.appendChild(bar);
    }
    bar.classList.remove('hidden');
    updateBatchStatusBar();
}

function hideBatchStatusBar() {
    const bar = document.getElementById('batchStatusBar');
    if (bar) {
        bar.classList.add('hidden');
    }
}

function createBatchStatusBar() {
    const bar = document.createElement('div');
    bar.id = 'batchStatusBar';
    bar.className = 'batch-status-bar';
    
    const countSpan = document.createElement('span');
    countSpan.className = 'batch-count';
    countSpan.textContent = '已选择 0 项';
    
    const selectAllBtn = document.createElement('button');
    selectAllBtn.className = 'batch-action-btn';
    selectAllBtn.textContent = '全选';
    selectAllBtn.onclick = () => batchSelectAll();
    
    const tipSpan = document.createElement('span');
    tipSpan.className = 'batch-tip';
    tipSpan.textContent = '右键选中项进行操作';
    
    const cancelBtn = document.createElement('button');
    cancelBtn.className = 'batch-cancel-btn';
    cancelBtn.textContent = '取消';
    cancelBtn.onclick = () => toggleBatchSelectMode(false);
    
    bar.appendChild(countSpan);
    bar.appendChild(selectAllBtn);
    bar.appendChild(tipSpan);
    bar.appendChild(cancelBtn);
    
    return bar;
}

function updateBatchStatusBar() {
    const bar = document.getElementById('batchStatusBar');
    if (!bar) return;
    
    const count = batchSelectState.selectedIds.size;
    const countSpan = bar.querySelector('.batch-count');
    if (countSpan) {
        countSpan.textContent = `已选择 ${count} 项`;
    }
    
    // 更新全选按钮状态
    const selectAllBtn = bar.querySelector('.batch-action-btn');
    if (selectAllBtn) {
        const totalCount = getCurrentViewBookmarkCount();
        const allSelected = count > 0 && count === totalCount;
        selectAllBtn.textContent = allSelected ? '取消全选' : '全选';
        selectAllBtn.onclick = allSelected ? () => clearBatchSelection() : () => batchSelectAll();
    }
}

// 获取当前视图中的书签数量
function getCurrentViewBookmarkCount() {
    // 如果在文件夹内
    if (openFolderId && els.folderModal && !els.folderModal.classList.contains('hidden')) {
        const loc = findBookmarkLocation(openFolderId);
        if (loc && loc.bookmark.type === 'folder') {
            return (loc.bookmark.children || []).length;
        }
    }
    // 否则是根分类
    const currentCat = getActiveCategory();
    return currentCat ? (currentCat.bookmarks || []).length : 0;
}

// 全选当前视图中的所有书签
function batchSelectAll() {
    if (!batchSelectState.enabled) return;
    
    let bookmarks = [];
    let categoryId = appData.activeCategory;
    let folderId = null;
    
    // 如果在文件夹内
    if (openFolderId && els.folderModal && !els.folderModal.classList.contains('hidden')) {
        const loc = findBookmarkLocation(openFolderId);
        if (loc && loc.bookmark.type === 'folder') {
            bookmarks = loc.bookmark.children || [];
            categoryId = loc.categoryId;
            folderId = openFolderId;
        }
    } else {
        // 根分类
        const currentCat = getActiveCategory();
        if (currentCat) {
            bookmarks = currentCat.bookmarks || [];
            categoryId = currentCat.id;
        }
    }
    
    // 清除之前的选择
    batchSelectState.selectedIds.clear();
    batchSelectState.categoryId = categoryId;
    batchSelectState.folderId = folderId;
    
    // 选中所有书签
    bookmarks.forEach(bm => {
        if (bm && bm.id) {
            batchSelectState.selectedIds.add(bm.id);
        }
    });
    
    // 更新UI
    document.querySelectorAll('.bookmark-card').forEach(card => {
        const id = card.dataset.id;
        if (batchSelectState.selectedIds.has(id)) {
            card.classList.add('batch-selected');
        } else {
            card.classList.remove('batch-selected');
        }
    });
    
    updateBatchStatusBar();
}

// 书签右键菜单
function showBookmarkContextMenu(bm, context, x, y, card) {
    hideBookmarkContextMenu();
    hideGridContextMenu();
    hideBatchMoveMenu();
    
    const menu = document.createElement('div');
    menu.className = 'context-menu';
    menu.id = 'bookmarkContextMenu';
    
    // 保存原始右键位置，供子菜单使用
    const originalX = x;
    const originalY = y;
    
    const isFolder = bm.type === 'folder';
    
    // 批量选择模式下的菜单
    if (batchSelectState.enabled && batchSelectState.selectedIds.size > 0) {
        const count = batchSelectState.selectedIds.size;
        
        // 创建文件夹（至少2个）
        if (count >= 2) {
            const createFolderItem = document.createElement('div');
            createFolderItem.className = 'context-menu-item';
            createFolderItem.innerHTML = '<span class="context-menu-icon">📁</span>创建文件夹';
            createFolderItem.onclick = () => {
                hideBookmarkContextMenu();
                batchCreateFolder();
            };
            menu.appendChild(createFolderItem);
        }
        
        // 移动到分类/文件夹
        const moveItem = document.createElement('div');
        moveItem.className = 'context-menu-item';
        moveItem.innerHTML = '<span class="context-menu-icon">📂</span>移动到...';
        moveItem.onclick = (e) => {
            // 先移除当前菜单的事件监听器，防止影响下一个菜单
            removeBookmarkContextMenuListeners();
            hideBookmarkContextMenu();
            // 使用setTimeout确保当前菜单完全关闭后再打开新菜单
            // 使用原始右键位置而不是点击菜单项的位置
            setTimeout(() => {
                showBatchMoveMenuAt(originalX, originalY);
            }, 0);
        };
        menu.appendChild(moveItem);
        
        // 分隔线
        const divider1 = document.createElement('div');
        divider1.className = 'context-menu-divider';
        menu.appendChild(divider1);
        
        // 批量删除
        const deleteItem = document.createElement('div');
        deleteItem.className = 'context-menu-item danger';
        deleteItem.innerHTML = '<span class="context-menu-icon">×</span>删除所选项';
        deleteItem.onclick = () => {
            hideBookmarkContextMenu();
            batchDeleteSelected();
        };
        menu.appendChild(deleteItem);
        
        // 分隔线
        const divider2 = document.createElement('div');
        divider2.className = 'context-menu-divider';
        menu.appendChild(divider2);
        
        // 取消选择
        const cancelItem = document.createElement('div');
        cancelItem.className = 'context-menu-item';
        cancelItem.innerHTML = '<span class="context-menu-icon">✕</span>取消选择';
        cancelItem.onclick = () => {
            hideBookmarkContextMenu();
            toggleBatchSelectMode(false);
        };
        menu.appendChild(cancelItem);
    } else {
        // 普通模式下的菜单
        // 编辑
        const editItem = document.createElement('div');
        editItem.className = 'context-menu-item';
        editItem.innerHTML = '<span class="context-menu-icon">✎</span>编辑';
        editItem.onclick = () => {
            hideBookmarkContextMenu();
            openEditBookmarkModal(bm, context);
        };
        menu.appendChild(editItem);
        
        // 批量选择
        const batchItem = document.createElement('div');
        batchItem.className = 'context-menu-item';
        batchItem.innerHTML = '<span class="context-menu-icon">☑</span>批量选择';
        batchItem.onclick = () => {
            hideBookmarkContextMenu();
            toggleBatchSelectMode(true);
            toggleBookmarkSelection(bm.id, card);
        };
        menu.appendChild(batchItem);
        
        // 分隔线
        const divider = document.createElement('div');
        divider.className = 'context-menu-divider';
        menu.appendChild(divider);
        
        // 删除
        const deleteItem = document.createElement('div');
        deleteItem.className = 'context-menu-item danger';
        deleteItem.innerHTML = '<span class="context-menu-icon">×</span>删除';
        deleteItem.onclick = () => {
            hideBookmarkContextMenu();
            deleteBookmark(bm.id);
        };
        menu.appendChild(deleteItem);
    }
    
    document.body.appendChild(menu);
    
    // 调整菜单位置
    adjustMenuPosition(menu, x, y);
    
    // 使用命名函数以便后续移除
    setTimeout(() => {
        addBookmarkContextMenuListeners();
    }, 0);
}

// 书签右键菜单事件监听器管理
let bookmarkContextMenuClickHandler = null;
let bookmarkContextMenuContextHandler = null;

function addBookmarkContextMenuListeners() {
    removeBookmarkContextMenuListeners();
    bookmarkContextMenuClickHandler = (e) => {
        const menu = document.getElementById('bookmarkContextMenu');
        if (menu && !menu.contains(e.target)) {
            hideBookmarkContextMenu();
        }
    };
    bookmarkContextMenuContextHandler = (e) => {
        const menu = document.getElementById('bookmarkContextMenu');
        if (menu && !menu.contains(e.target)) {
            hideBookmarkContextMenu();
        }
    };
    document.addEventListener('click', bookmarkContextMenuClickHandler);
    document.addEventListener('contextmenu', bookmarkContextMenuContextHandler);
}

function removeBookmarkContextMenuListeners() {
    if (bookmarkContextMenuClickHandler) {
        document.removeEventListener('click', bookmarkContextMenuClickHandler);
        bookmarkContextMenuClickHandler = null;
    }
    if (bookmarkContextMenuContextHandler) {
        document.removeEventListener('contextmenu', bookmarkContextMenuContextHandler);
        bookmarkContextMenuContextHandler = null;
    }
}

function hideBookmarkContextMenu() {
    removeBookmarkContextMenuListeners();
    const menu = document.getElementById('bookmarkContextMenu');
    if (menu) {
        menu.remove();
    }
}

function hideBookmarkContextMenuOnOutside(e) {
    const menu = document.getElementById('bookmarkContextMenu');
    if (menu && !menu.contains(e.target)) {
        hideBookmarkContextMenu();
    }
}

// 空白区域右键菜单
function showGridContextMenu(x, y, context = {}) {
    hideGridContextMenu();
    hideBookmarkContextMenu();
    hideCategoryContextMenu();
    hideBatchMoveMenu();
    
    const menu = document.createElement('div');
    menu.className = 'context-menu';
    menu.id = 'gridContextMenu';
    
    const categoryId = context.categoryId || appData.activeCategory;
    const folderId = context.folderId || null;
    
    // 添加书签
    const addBookmarkItem = document.createElement('div');
    addBookmarkItem.className = 'context-menu-item';
    addBookmarkItem.innerHTML = '<span class="context-menu-icon">➕</span>添加书签';
    addBookmarkItem.onclick = () => {
        hideGridContextMenu();
        openAddBookmarkModal({
            type: 'link',
            categoryId,
            folderId
        });
    };
    menu.appendChild(addBookmarkItem);
    
    // 新建文件夹（不在文件夹内时才显示）
    if (!folderId) {
        const addFolderItem = document.createElement('div');
        addFolderItem.className = 'context-menu-item';
        addFolderItem.innerHTML = '<span class="context-menu-icon">📁</span>新建文件夹';
        addFolderItem.onclick = () => {
            hideGridContextMenu();
            openAddBookmarkModal({
                type: 'folder',
                categoryId,
                folderId: null
            });
        };
        menu.appendChild(addFolderItem);
    }
    
    // 分隔线
    const divider = document.createElement('div');
    divider.className = 'context-menu-divider';
    menu.appendChild(divider);
    
    // 打开设置
    const settingsItem = document.createElement('div');
    settingsItem.className = 'context-menu-item';
    settingsItem.innerHTML = '<span class="context-menu-icon">⚙️</span>设置';
    settingsItem.onclick = () => {
        hideGridContextMenu();
        openSettingsModal();
    };
    menu.appendChild(settingsItem);
    
    document.body.appendChild(menu);
    
    // 调整菜单位置
    adjustMenuPosition(menu, x, y);
    
    setTimeout(() => {
        addGridContextMenuListeners();
    }, 0);
}

// 空白区域右键菜单事件监听器管理
let gridContextMenuClickHandler = null;
let gridContextMenuContextHandler = null;

function addGridContextMenuListeners() {
    removeGridContextMenuListeners();
    gridContextMenuClickHandler = (e) => {
        const menu = document.getElementById('gridContextMenu');
        if (menu && !menu.contains(e.target)) {
            hideGridContextMenu();
        }
    };
    gridContextMenuContextHandler = (e) => {
        const menu = document.getElementById('gridContextMenu');
        if (menu && !menu.contains(e.target)) {
            hideGridContextMenu();
        }
    };
    document.addEventListener('click', gridContextMenuClickHandler);
    document.addEventListener('contextmenu', gridContextMenuContextHandler);
}

function removeGridContextMenuListeners() {
    if (gridContextMenuClickHandler) {
        document.removeEventListener('click', gridContextMenuClickHandler);
        gridContextMenuClickHandler = null;
    }
    if (gridContextMenuContextHandler) {
        document.removeEventListener('contextmenu', gridContextMenuContextHandler);
        gridContextMenuContextHandler = null;
    }
}

function hideGridContextMenu() {
    removeGridContextMenuListeners();
    const menu = document.getElementById('gridContextMenu');
    if (menu) {
        menu.remove();
    }
}

function hideGridContextMenuOnOutside(e) {
    const menu = document.getElementById('gridContextMenu');
    if (menu && !menu.contains(e.target)) {
        hideGridContextMenu();
    }
}

function showBatchMoveMenuAt(x, y) {
    const selectedIds = Array.from(batchSelectState.selectedIds);
    if (selectedIds.length === 0) return;
    
    // 先关闭所有其他菜单
    hideBatchMoveMenu();
    hideBookmarkContextMenu();
    hideGridContextMenu();
    hideCategoryContextMenu();
    
    const menu = document.createElement('div');
    menu.className = 'context-menu batch-move-menu';
    menu.id = 'batchMoveMenu';
    
    // 收集所有选中的书签ID，用于排除不能作为目标的文件夹
    const selectedIdSet = new Set(selectedIds);
    
    appData.categories.forEach(cat => {
        // 分类标题
        const catItem = document.createElement('div');
        catItem.className = 'context-menu-item category-item';
        const isCurrent = cat.id === batchSelectState.categoryId && !batchSelectState.folderId;
        const icon = document.createElement('span');
        icon.className = 'context-menu-icon';
        icon.textContent = isCurrent ? '✓' : '📂';
        catItem.append(icon, document.createTextNode(cat.name));
        if (isCurrent) {
            catItem.classList.add('current');
        } else {
            catItem.onclick = () => {
                hideBatchMoveMenu();
                batchMoveToTarget(cat.id, null);
            };
        }
        menu.appendChild(catItem);
        
        // 该分类下的文件夹
        const folders = (cat.bookmarks || []).filter(b => b.type === 'folder');
        folders.forEach(folder => {
            // 排除被选中的文件夹和当前所在的文件夹
            if (selectedIdSet.has(folder.id)) return;
            const isFolderCurrent = cat.id === batchSelectState.categoryId && folder.id === batchSelectState.folderId;
            
            const folderItem = document.createElement('div');
            folderItem.className = 'context-menu-item folder-item';
            const marker = document.createElement('span');
            marker.className = 'context-menu-icon';
            marker.textContent = isFolderCurrent ? '✓' : '';
            const indent = document.createElement('span');
            indent.className = 'folder-indent';
            folderItem.append(marker, indent, document.createTextNode(`📁 ${folder.title}`));
            if (isFolderCurrent) {
                folderItem.classList.add('current');
            } else {
                folderItem.onclick = () => {
                    hideBatchMoveMenu();
                    batchMoveToTarget(cat.id, folder.id);
                };
            }
            menu.appendChild(folderItem);
        });
    });
    
    document.body.appendChild(menu);
    
    // 调整菜单位置
    adjustMenuPosition(menu, x, y);
    
    setTimeout(() => {
        addBatchMoveMenuListeners();
    }, 0);
}

// 批量移动菜单事件监听器管理
let batchMoveMenuClickHandler = null;
let batchMoveMenuContextHandler = null;

function addBatchMoveMenuListeners() {
    removeBatchMoveMenuListeners();
    batchMoveMenuClickHandler = (e) => {
        const menu = document.getElementById('batchMoveMenu');
        if (menu && !menu.contains(e.target)) {
            hideBatchMoveMenu();
        }
    };
    batchMoveMenuContextHandler = (e) => {
        const menu = document.getElementById('batchMoveMenu');
        if (menu && !menu.contains(e.target)) {
            hideBatchMoveMenu();
        }
    };
    document.addEventListener('click', batchMoveMenuClickHandler);
    document.addEventListener('contextmenu', batchMoveMenuContextHandler);
}

function removeBatchMoveMenuListeners() {
    if (batchMoveMenuClickHandler) {
        document.removeEventListener('click', batchMoveMenuClickHandler);
        batchMoveMenuClickHandler = null;
    }
    if (batchMoveMenuContextHandler) {
        document.removeEventListener('contextmenu', batchMoveMenuContextHandler);
        batchMoveMenuContextHandler = null;
    }
}

function batchCreateFolder() {
    const selectedIds = Array.from(batchSelectState.selectedIds);
    if (selectedIds.length < 2) {
        alert('请至少选择 2 个书签来创建文件夹');
        return;
    }
    
    const folderName = prompt('请输入文件夹名称：', '新文件夹');
    if (!folderName || !folderName.trim()) return;
    
    const categoryId = batchSelectState.categoryId;
    const parentFolderId = batchSelectState.folderId;
    
    const targetList = getBookmarkList(categoryId, parentFolderId);
    const sources = selectedIds.map(id => findBookmarkLocation(id));
    if (!targetList || sources.some(source => source?.listRef !== targetList)) return;
    if (sources.some(source => !canPlaceBookmark(source.bookmark, parentFolderId, 1))) {
        alert('文件夹最多只能嵌套 3 级');
        return;
    }
    
    const firstLoc = sources[0];
    const bookmarksToMove = sources.map(source => source.bookmark);
    
    // 从原位置移除书签
    for (const id of selectedIds) {
        removeBookmarkById(id);
    }
    
    // 创建新文件夹
    const newFolder = {
        id: generateId('folder'),
        type: 'folder',
        title: folderName.trim(),
        children: bookmarksToMove
    };
    
    targetList.splice(Math.min(firstLoc.index, targetList.length), 0, newFolder);

    // 批量操作是重要操作，立即保存
    saveData({ immediate: true });
    toggleBatchSelectMode(false);
    renderApp({ skipAnimation: true });
    refreshOpenFolderView({ skipAnimation: true });
}

// 批量删除选中的书签
async function batchDeleteSelected() {
    const selectedIds = Array.from(batchSelectState.selectedIds);
    if (selectedIds.length === 0) return;
    
    const count = selectedIds.length;
    const confirmMsg = count === 1 
        ? '确定删除所选书签吗？' 
        : `确定删除所选的 ${count} 个书签吗？`;
    
    const confirmed = await showConfirmDialog(confirmMsg, { danger: true, confirmText: '删除' });
    if (!confirmed) return;
    
    const sourceFolderId = batchSelectState.folderId;
    const sourceCategoryId = batchSelectState.categoryId;
    
    // 删除所有选中的书签
    for (const id of selectedIds) {
        removeBookmarkById(id);
    }
    
    // 检查源文件夹是否需要清理（变空或只剩一个）
    if (sourceFolderId) {
        checkAndRemoveEmptyFolder(sourceFolderId, sourceCategoryId);
    }
    
    // 批量操作是重要操作，立即保存
    saveData({ immediate: true });
    toggleBatchSelectMode(false);
    renderApp({ skipAnimation: true });
    refreshOpenFolderView({ skipAnimation: true });
}

function hideBatchMoveMenu() {
    removeBatchMoveMenuListeners();
    const menu = document.getElementById('batchMoveMenu');
    if (menu) {
        menu.remove();
    }
}

function batchMoveToCategory(targetCategoryId) {
    batchMoveToTarget(targetCategoryId, null);
}

function batchMoveToTarget(targetCategoryId, targetFolderId) {
    const selectedIds = Array.from(batchSelectState.selectedIds);
    if (selectedIds.length === 0) return;

    const sourceFolderId = batchSelectState.folderId;
    const sourceCategoryId = batchSelectState.categoryId;

    const targetList = getBookmarkList(targetCategoryId, targetFolderId);
    const sources = selectedIds.map(id => findBookmarkLocation(id));
    if (!targetList || sources.some(source => !source || source.listRef === targetList ||
        source.parentFolderId !== sourceFolderId || source.categoryId !== sourceCategoryId)) return;
    if (sources.some(source => !canPlaceBookmark(source.bookmark, targetFolderId))) {
        showToast('无法移入自身、子文件夹或超过三级的目录');
        return;
    }
    for (const source of sources) targetList.push(removeBookmarkAtLocation(source));

    // 检查源文件夹是否需要清理（变空或只剩一个）
    if (sourceFolderId) {
        checkAndRemoveEmptyFolder(sourceFolderId, sourceCategoryId);
    }
    
    toggleBatchSelectMode(false);
    appData.activeCategory = targetCategoryId;
    saveData({ immediate: true });
    
    // 如果移动到了文件夹，打开该文件夹
    if (targetFolderId) {
        renderApp({ skipAnimation: true });
        openFolderModal(targetFolderId);
    } else {
        // 如果当前在文件夹视图中，关闭它
        if (openFolderId) {
            closeFolderModal();
        }
        renderApp({ skipAnimation: true });
    }
}

// ===== 书签搜索功能 =====
const bookmarkSearchState = {
    query: '',
    results: [],
    isSearching: false
};
let searchDebounceTimer = null;

function bindBookmarkSearchEvents() {
    if (!els.bookmarkSearchInput) return;
    
    els.bookmarkSearchInput.addEventListener('input', (e) => {
        const query = e.target.value.trim();
        
        // 显示/隐藏清除按钮
        if (els.clearBookmarkSearch) {
            els.clearBookmarkSearch.classList.toggle('hidden', !query);
        }
        
        // 防抖搜索
        if (searchDebounceTimer) {
            clearTimeout(searchDebounceTimer);
        }
        
        searchDebounceTimer = setTimeout(() => {
            searchDebounceTimer = null;
            if (els.bookmarkSearchInput.value.trim() === query) performBookmarkSearch(query);
        }, 150);
    });
    
    // 清除搜索
    if (els.clearBookmarkSearch) {
        els.clearBookmarkSearch.addEventListener('click', () => {
            els.bookmarkSearchInput.value = '';
            els.clearBookmarkSearch.classList.add('hidden');
            clearBookmarkSearch();
        });
    }
    
    // ESC 键清除搜索
    els.bookmarkSearchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            if (els.bookmarkSearchInput.value) {
                els.bookmarkSearchInput.value = '';
                els.clearBookmarkSearch?.classList.add('hidden');
                clearBookmarkSearch();
                e.stopPropagation();
            }
        }
    });
}

function performBookmarkSearch(query) {
    bookmarkSearchState.query = query;
    
    if (!query) {
        clearBookmarkSearch();
        return;
    }
    
    // 搜索所有分类中的书签（包括文件夹内的）
    const results = [];
    const queryLower = query.toLowerCase();
    
    appData.categories.forEach(category => {
        searchInBookmarkList(category.bookmarks, category, null, queryLower, results);
    });
    
    bookmarkSearchState.results = results;
    bookmarkSearchState.isSearching = true;
    
    renderSearchResults(results, query);
}

function searchInBookmarkList(bookmarks, category, parentFolder, queryLower, results) {
    if (!Array.isArray(bookmarks)) return;
    
    bookmarks.forEach(bm => {
        const titleMatch = bm.title?.toLowerCase().includes(queryLower);
        const urlMatch = bm.url?.toLowerCase().includes(queryLower);
        
        if (titleMatch || urlMatch) {
            results.push({
                bookmark: bm,
                category: category,
                parentFolder: parentFolder,
                matchType: titleMatch ? 'title' : 'url'
            });
        }
        
        // 递归搜索文件夹内容
        if (bm.type === 'folder' && Array.isArray(bm.children)) {
            searchInBookmarkList(bm.children, category, bm, queryLower, results);
        }
    });
}

function renderSearchResults(results, query) {
    if (!els.searchResultsPanel || !els.searchResultsGrid) return;
    
    const content = document.querySelector('.content');
    content?.classList.add('searching');
    
    els.searchResultsPanel.classList.remove('hidden');
    els.searchResultsGrid.innerHTML = '';
    
    // 更新结果计数
    if (els.searchResultsCount) {
        els.searchResultsCount.textContent = `找到 ${results.length} 个结果`;
    }
    
    if (results.length === 0) {
        els.searchResultsGrid.innerHTML = `
            <div class="search-empty">
                <div class="empty-icon">🔍</div>
                <div class="empty-text">未找到匹配的书签</div>
                <div class="empty-hint">尝试使用其他关键词搜索</div>
            </div>
        `;
        return;
    }
    
    // 渲染搜索结果
    results.forEach((result, index) => {
        const card = createSearchResultCard(result, query, index);
        els.searchResultsGrid.appendChild(card);
    });
}

function createSearchResultCard(result, query, index) {
    const { bookmark: bm, category, parentFolder } = result;
    const isFolder = bm.type === 'folder';
    
    const card = document.createElement(isFolder ? 'div' : 'a');
    card.className = 'bookmark-card search-result-card';
    const href = isFolder ? '' : normalizeUrlInput(bm.url);
    if (href) {
        card.href = href;
        card.target = '_self';
    }
    card.style.animationDelay = `${Math.min(index * 0.03, 0.3)}s`;
    
    // 图标
    const icon = document.createElement('img');
    icon.className = 'bookmark-icon';
    icon.src = resolveBookmarkIcon(bm);
    icon.alt = '';
    icon.loading = 'lazy';
    attachIconErrorHandler(icon);
    
    if (isFolder) {
        const grid = createFolderIconGrid(bm);
        card.appendChild(grid);
    } else {
        card.appendChild(icon);
    }
    
    // 标题（带高亮）
    const title = document.createElement('span');
    title.className = 'bookmark-title';
    title.innerHTML = highlightText(bm.title || '', query);
    card.appendChild(title);
    
    // 分类标签
    const categoryTag = document.createElement('span');
    categoryTag.className = 'category-tag';
    let tagText = category.name;
    if (parentFolder) {
        tagText += ` / ${parentFolder.title}`;
    }
    categoryTag.textContent = tagText;
    categoryTag.title = tagText;
    card.appendChild(categoryTag);
    
    // 点击事件
    if (isFolder) {
        card.addEventListener('click', (e) => {
            e.preventDefault();
            // 切换到对应分类并打开文件夹
            if (category.id !== appData.activeCategory) {
                appData.activeCategory = category.id;
                renderCategories({ skipAnimation: true });
            }
            clearBookmarkSearch();
            renderApp({ skipAnimation: true });
            setTimeout(() => {
                openFolderModal(bm.id, {});
            }, 100);
        });
    } else {
        // 普通书签点击时，如果有中键或修饰键则新标签打开
        card.addEventListener('click', (e) => {
            // 如果是左键无修饰键，直接跳转（默认行为）
            // 不阻止默认行为
        });
        card.addEventListener('auxclick', (e) => {
            if (e.button === 1) {
                // 中键点击，新标签打开
                e.preventDefault();
                if (href) window.open(href, '_blank', 'noopener,noreferrer');
            }
        });
    }
    
    // 右键菜单
    card.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        e.stopPropagation();
        showSearchResultContextMenu(result, e.clientX, e.clientY, card);
    });
    
    return card;
}

function highlightText(text, query) {
    if (!query || !text) return escapeHtml(text);
    
    const regex = new RegExp(`(${escapeRegExp(query)})`, 'gi');
    return escapeHtml(text).replace(regex, '<span class="search-highlight">$1</span>');
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

function escapeRegExp(str) {
    return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function clearBookmarkSearch() {
    clearTimeout(searchDebounceTimer);
    searchDebounceTimer = null;
    if (els.bookmarkSearchInput) els.bookmarkSearchInput.value = '';
    els.clearBookmarkSearch?.classList.add('hidden');
    bookmarkSearchState.query = '';
    bookmarkSearchState.results = [];
    bookmarkSearchState.isSearching = false;
    
    const content = document.querySelector('.content');
    content?.classList.remove('searching');
    
    if (els.searchResultsPanel) {
        els.searchResultsPanel.classList.add('hidden');
    }
    if (els.searchResultsGrid) {
        els.searchResultsGrid.innerHTML = '';
    }
}

function showSearchResultContextMenu(result, x, y, card) {
    hideBookmarkContextMenu();
    hideCategoryContextMenu();
    hideGridContextMenu();
    hideBatchMoveMenu();
    
    const { bookmark: bm, category, parentFolder } = result;
    
    const menu = document.createElement('div');
    menu.className = 'context-menu';
    menu.id = 'bookmarkContextMenu';
    
    // 跳转到位置
    const gotoItem = document.createElement('div');
    gotoItem.className = 'context-menu-item';
    gotoItem.innerHTML = '<span class="context-menu-icon">📍</span>跳转到位置';
    gotoItem.onclick = () => {
        hideBookmarkContextMenu();
        // 切换到对应分类
        if (category.id !== appData.activeCategory) {
            appData.activeCategory = category.id;
        }
        clearBookmarkSearch();
        renderApp({ skipAnimation: true });
        
        // 如果在文件夹内，打开文件夹
        if (parentFolder) {
            setTimeout(() => {
                openFolderModal(parentFolder.id, {});
            }, 100);
        }
    };
    menu.appendChild(gotoItem);
    
    // 编辑
    const editItem = document.createElement('div');
    editItem.className = 'context-menu-item';
    editItem.innerHTML = '<span class="context-menu-icon">✎</span>编辑';
    editItem.onclick = () => {
        hideBookmarkContextMenu();
        clearBookmarkSearch();
        openEditBookmarkModal(bm, {
            categoryId: category.id,
            folderId: parentFolder?.id || null
        });
    };
    menu.appendChild(editItem);
    
    // 分隔线
    const divider = document.createElement('div');
    divider.className = 'context-menu-divider';
    menu.appendChild(divider);
    
    // 删除
    const deleteItem = document.createElement('div');
    deleteItem.className = 'context-menu-item danger';
    deleteItem.innerHTML = '<span class="context-menu-icon">×</span>删除';
    deleteItem.onclick = () => {
        hideBookmarkContextMenu();
        const name = bm.title || '此项目';
        if (confirm(`确定删除"${name}"？`)) {
            removeBookmarkById(bm.id);
            saveData({ immediate: true });
            renderBookmarks();
            refreshOpenFolderView();
            // 重新搜索
            performBookmarkSearch(bookmarkSearchState.query);
        }
    };
    menu.appendChild(deleteItem);
    
    document.body.appendChild(menu);
    
    // 调整菜单位置
    adjustMenuPosition(menu, x, y);
    
    setTimeout(() => {
        addBookmarkContextMenuListeners();
    }, 0);
}

async function deleteCategory(id) {
    const confirmed = await showConfirmDialog('确定要删除这个分类及其所有书签吗？', { danger: true, confirmText: '删除' });
    if (!confirmed) return;
    
    appData.categories = appData.categories.filter(c => c.id !== id);
    // 如果删除了当前激活的分类，切换到第一个
    if (appData.activeCategory === id) {
        appData.activeCategory = appData.categories[0].id;
    }
    if (openFolderCategoryId === id) {
        closeFolderModal();
    }
    // 删除是重要操作，立即保存
    saveData({ immediate: true });
    renderApp();
}

async function deleteBookmark(id) {
    const loc = findBookmarkLocation(id);
    if (!loc) return;
    const name = loc.bookmark.title || '此项目';
    const confirmed = await showConfirmDialog(`确定删除${name}”？`, { danger: true, confirmText: '删除' });
    if (!confirmed) return;
    removeBookmarkById(id);
    // 删除是重要操作，立即保存
    saveData({ immediate: true });
    renderApp({ skipAnimation: true });
    refreshOpenFolderView({ skipAnimation: true });
}

// --- 模态框与表单 ---

function resetModalState() {
    modalState.editingId = null;
    modalState.originalFields = null;
    modalState.type = 'link';
    modalState.originCategoryId = null;
    modalState.originFolderId = null;
    modalState.originIndex = -1;
    modalState.targetCategoryId = appData.activeCategory;
    modalState.targetFolderId = null;
    modalState.lockType = false;
}

function setModalType(type, { lock = false, disableFolder = false } = {}) {
    const nextType = type === 'folder' ? 'folder' : 'link';
    modalState.type = nextType;
    modalState.lockType = lock;
    Array.from(els.bookmarkTypeButtons || []).forEach(btn => {
        const isFolderBtn = btn.dataset.type === 'folder';
        const isActive = btn.dataset.type === nextType;
        btn.classList.toggle('active', isActive);
        
        if (isFolderBtn && disableFolder) {
            btn.disabled = true;
            btn.title = '文件夹最多只能创建三级';
        } else {
            btn.disabled = lock && !isActive;
            btn.title = '';
        }
    });
    Array.from(els.typeSections || []).forEach(section => {
        const isLinkSection = section.classList.contains('type-link');
        const isFolderSection = section.classList.contains('type-folder');
        const shouldShow = nextType === 'link' ? isLinkSection : isFolderSection;
        section.classList.toggle('hidden', !shouldShow);
    });
    if (els.bookmarkUrl) {
        els.bookmarkUrl.required = nextType === 'link';
        if (nextType === 'folder') {
            els.bookmarkUrl.value = '';
        }
    }
    if (nextType === 'folder') {
        resetAutoIconSelection({ hideContainers: true });
        showCustomIconControls(false);
        setIconPreviewSource('');
    } else {
        ensureAutoIconContainersVisible();
        const activeIconType = document.querySelector('input[name="iconType"]:checked');
        toggleIconInput(activeIconType ? activeIconType.value : 'favicon');
    }
    updateModalTitle();
}

function updateModalTitle() {
    if (!els.modalTitle) return;
    const isEdit = !!modalState.editingId;
    if (modalState.type === 'folder') {
        els.modalTitle.textContent = isEdit ? '编辑文件夹' : '新建文件夹';
    } else {
        els.modalTitle.textContent = isEdit ? '编辑网址' : '添加网址';
    }
}

function updateCategoryFieldVisibility(isInsideFolder) {
    if (els.categoryFormGroup) {
        els.categoryFormGroup.classList.toggle('hidden', isInsideFolder);
    }
}

function openAddBookmarkModal(options = {}) {
    // 打开模态框时退出批量选择模式
    if (batchSelectState.enabled) {
        toggleBatchSelectMode(false);
    }
    
    resetModalState();
    modalState.type = options.type === 'folder' ? 'folder' : 'link';
    modalState.targetCategoryId = options.categoryId || appData.activeCategory;
    modalState.targetFolderId = options.folderId || null;
    pendingAutoIconSelectionSrc = null;
    lastAutoIconUrl = '';
    resetAutoIconSelection({ hideContainers: modalState.type !== 'link' });
    resetCustomIconState();
    els.bookmarkForm.reset();
    els.bookmarkCategory.value = modalState.targetCategoryId;
    
    const depth = getFolderDepth(modalState.targetFolderId);
    const disableFolder = depth >= 3;
    if (modalState.type === 'folder' && disableFolder) {
        modalState.type = 'link';
    }

    setModalType(modalState.type, { lock: false, disableFolder });
    updateModalTitle();
    updateCategoryFieldVisibility(!!modalState.targetFolderId);
    if (modalState.type === 'link') {
        setIconPreviewSource('');
    }
    animateModalVisibility(els.bookmarkModal, { open: true });
}

function bookmarkEditFields(bookmark) {
    if (bookmark.type === 'folder') return [bookmark.title];
    return [bookmark.title, bookmark.url, bookmark.iconType, bookmark.icon];
}

function openEditBookmarkModal(bm, context = {}) {
    // 打开模态框时退出批量选择模式
    if (batchSelectState.enabled) {
        toggleBatchSelectMode(false);
    }
    
    resetModalState();
    modalState.editingId = bm.id;
    modalState.originalFields = bookmarkEditFields(bm);
    modalState.type = bm.type === 'folder' ? 'folder' : 'link';
    modalState.lockType = true;
    const loc = findBookmarkLocation(bm.id);
    modalState.originCategoryId = loc?.categoryId || context.categoryId || appData.activeCategory;
    modalState.originFolderId = loc?.parentFolderId || context.folderId || null;
    modalState.originIndex = loc?.index ?? -1;
    modalState.targetCategoryId = modalState.originCategoryId;
    modalState.targetFolderId = modalState.originFolderId;
    pendingAutoIconSelectionSrc = bm.iconType === 'favicon' ? bm.icon : null;
    lastAutoIconUrl = '';
    resetAutoIconSelection({ hideContainers: modalState.type !== 'link' });
    resetCustomIconState();
    els.bookmarkTitle.value = bm.title || '';
    els.bookmarkCategory.value = modalState.targetCategoryId;
    
    const depth = getFolderDepth(modalState.targetFolderId);
    const disableFolder = depth >= 3;
    setModalType(modalState.type, { lock: modalState.lockType, disableFolder });

    updateCategoryFieldVisibility(!!modalState.targetFolderId);
    if (modalState.type === 'link') {
        els.bookmarkUrl.value = bm.url;
        // 设置图标状态
        if (bm.iconType === 'custom') {
            document.querySelector('input[name="iconType"][value="custom"]').checked = true;
            toggleIconInput('custom');
            selectedCustomIconSrc = bm.icon || '';
            activateCustomIconTab('upload');
            setIconPreviewSource(bm.icon);
        } else {
            document.querySelector('input[name="iconType"][value="favicon"]').checked = true;
            toggleIconInput('favicon');
            // 编辑模式：展示已保存的图标作为候选列表，不自动在线获取
            _showSavedIconsAsCandidates(bm);
        }
    }

    updateModalTitle();
    animateModalVisibility(els.bookmarkModal, { open: true });
}

function checkModalOpenState() {
    const modals = [els.bookmarkModal, els.categoryModal, els.settingsModal, els.folderModal];
    const anyOpen = modals.some(m => m && !m.classList.contains('hidden'));
    document.body.classList.toggle('modal-open', anyOpen);
}

function computeTransformFromRect(sourceRect, targetRect) {
    if (!sourceRect || !targetRect) return null;
    const sourceCenterX = sourceRect.left + sourceRect.width / 2;
    const sourceCenterY = sourceRect.top + sourceRect.height / 2;
    const targetCenterX = targetRect.left + targetRect.width / 2;
    const targetCenterY = targetRect.top + targetRect.height / 2;
    const translateX = sourceCenterX - targetCenterX;
    const translateY = sourceCenterY - targetCenterY;
    const scaleX = Math.max(0.35, Math.min(1.1, sourceRect.width / targetRect.width));
    const scaleY = Math.max(0.35, Math.min(1.1, sourceRect.height / targetRect.height));
    return `translate(${translateX}px, ${translateY}px) scale(${scaleX}, ${scaleY})`;
}

function rememberFolderAnchor(folderId, anchorElement, fallbackRect) {
    const rect = anchorElement?.getBoundingClientRect() || fallbackRect || null;
    folderAnchorSnapshot = { folderId, rect, element: anchorElement || null };
    if (els.folderModal && rect) {
        modalAnchors.set(els.folderModal, rect);
    }
}

function resolveFolderAnchorRect(folderId) {
    if (folderAnchorSnapshot.folderId && folderId && folderAnchorSnapshot.folderId === folderId) {
        const liveRect = folderAnchorSnapshot.element?.getBoundingClientRect();
        if (liveRect) return liveRect;
        if (folderAnchorSnapshot.rect) return folderAnchorSnapshot.rect;
    }
    const anchorEl = findBookmarkCardElement(folderId);
    return anchorEl?.getBoundingClientRect() || null;
}

function animateModalVisibility(modal, { open, anchorRect, onHidden } = {}) {
    if (!modal) {
        if (!open && onHidden) onHidden();
        return Promise.resolve();
    }
    const content = modal.querySelector('.modal-content');
    const alreadyClosed = !open && modal.classList.contains('hidden');
    if (alreadyClosed) {
        if (onHidden) onHidden();
        return Promise.resolve();
    }
    if (!content || typeof modal.animate !== 'function') {
        modal.classList.toggle('hidden', !open);
        modal.style.opacity = open ? '1' : '';
        modal.style.visibility = open ? 'visible' : 'hidden';
        checkModalOpenState();
        if (open) document.body.classList.add('modal-open');
        if (!open && onHidden) onHidden();
        return Promise.resolve();
    }

    const wasHidden = modal.classList.contains('hidden');
    if (open) {
        if (anchorRect) {
            modalAnchors.set(modal, anchorRect);
        } else {
            modalAnchors.delete(modal);
        }
    }
    const effectiveAnchor = open ? (anchorRect || null) : (anchorRect || modalAnchors.get(modal) || null);

    const modalStyle = getComputedStyle(modal);
    const contentStyle = getComputedStyle(content);
    const snapshot = {
        modalOpacity: parseFloat(modalStyle.opacity) || 0,
        contentOpacity: parseFloat(contentStyle.opacity) || 0,
        contentTransform: contentStyle.transform === 'none' ? 'translate3d(0,0,0)' : contentStyle.transform
    };

    const existingAnimations = modalAnimations.get(modal);
    if (existingAnimations) {
        existingAnimations.forEach(anim => anim.cancel());
        modalAnimations.delete(modal);
    }

    if (wasHidden) {
        modal.style.opacity = '0';
        modal.style.visibility = 'hidden';
        modal.classList.remove('hidden');
        // Force reflow so we measure the post-layout size before animating
        modal.getBoundingClientRect();
    }

    const targetRect = content.getBoundingClientRect();
    const anchorTransform = computeTransformFromRect(effectiveAnchor, targetRect);
    const fallbackClosedTransform = 'translateY(14px) scale(0.94)';

    const backdropFromOpacity = Number.isFinite(snapshot.modalOpacity) ? Math.min(1, Math.max(0, snapshot.modalOpacity)) : 0;
    const contentFromOpacity = Number.isFinite(snapshot.contentOpacity) ? Math.min(1, Math.max(0, snapshot.contentOpacity)) : 0;

    const fromTransform = open
        ? (wasHidden ? (anchorTransform || fallbackClosedTransform) : snapshot.contentTransform)
        : snapshot.contentTransform;
    const toTransform = open ? 'translate3d(0,0,0) scale(1)' : (anchorTransform || fallbackClosedTransform);
    const startBackdropOpacity = wasHidden ? 0 : backdropFromOpacity;
    const startContentOpacity = wasHidden ? 0 : contentFromOpacity;
    const targetUiOpacity = getUiOpacity();
    const contentToOpacity = open ? targetUiOpacity : 0;

    modal.style.visibility = 'visible';
    document.body.classList.add('modal-open');

    const easingOpen = 'cubic-bezier(0.16, 1, 0.3, 1)';
    const easingClose = 'cubic-bezier(0.4, 0, 0.2, 1)';

    const backdropAnimation = modal.animate(
        [
            { opacity: startBackdropOpacity },
            { opacity: open ? 1 : 0 }
        ],
        { duration: open ? 260 : 220, easing: open ? easingOpen : easingClose, fill: 'forwards' }
    );

    const contentAnimation = content.animate(
        [
            { opacity: startContentOpacity, transform: fromTransform },
            { opacity: contentToOpacity, transform: toTransform }
        ],
        { duration: open ? 320 : 260, easing: open ? easingOpen : easingClose, fill: 'forwards' }
    );

    modalAnimations.set(modal, [backdropAnimation, contentAnimation]);

    const finish = () => {
        if (modalAnimations.get(modal)?.[0] !== backdropAnimation) return;
        modalAnimations.delete(modal);
        if (open) {
            modal.style.opacity = '1';
            modal.style.visibility = 'visible';
        } else {
            modal.style.opacity = '';
            modal.style.visibility = 'hidden';
            modal.classList.add('hidden');
        }
        content.style.transform = '';
        content.style.opacity = '';
        checkModalOpenState();
        if (!open && onHidden) onHidden();
    };

    return Promise.all([
        backdropAnimation.finished.catch(() => {}),
        contentAnimation.finished.catch(() => {})
    ]).then(finish, finish);
}

function closeModalWithAnimation(modal, onHidden) {
    return animateModalVisibility(modal, { open: false }).then(() => {
        if (onHidden) onHidden();
    });
}

function closeModals(options = {}) {
    const keepFolderOpen = options.keepFolderOpen === true;
    const generation = sessionGeneration;
    autoIconLoadId++;
    
    const cleanup = () => {
        if (generation !== sessionGeneration) return;
        resetAutoIconSelection({ hideContainers: true });
        resetCustomIconState();
        resetModalState();
        pendingAutoIconSelectionSrc = null;
        selectedAutoIcon = null;
        setIconPreviewSource('');
    };

    const closers = [];
    if (els.bookmarkModal && !els.bookmarkModal.classList.contains('hidden')) {
        closers.push(closeModalWithAnimation(els.bookmarkModal));
    }
    if (els.categoryModal && !els.categoryModal.classList.contains('hidden')) {
        closers.push(closeModalWithAnimation(els.categoryModal));
    }
    if (els.settingsModal && !els.settingsModal.classList.contains('hidden')) {
        closers.push(closeSettingsModal());
    }
    if (!keepFolderOpen && els.folderModal && !els.folderModal.classList.contains('hidden')) {
        closers.push(closeFolderModal());
    }

    if (closers.length === 0) {
        cleanup();
        return;
    }

    Promise.all(closers).then(cleanup);
}

function toggleIconInput(type) {
    if (modalState.type === 'folder') return;
    if (type === 'custom') {
        showCustomIconControls(true);
        resetAutoIconSelection({ hideContainers: true });
        if (selectedCustomIconSrc) {
            setIconPreviewSource(selectedCustomIconSrc);
        } else if (customIconMode === 'swatch') {
            applySwatchIcon();
        } else {
            setIconPreviewSource('');
        }
    } else {
        showCustomIconControls(false);
        ensureAutoIconContainersVisible();
        // 编辑已有书签时，不自动获取图标，仅新建时自动获取
        if (modalState.editingId) {
            // 编辑模式：如果已有候选图标则保持，否则提示手动获取
            if (!autoIconCandidates.length) {
                setAutoIconStatus('点击「重新获取图标」按钮以在线获取图标。');
            }
        } else if (els.bookmarkUrl.value.trim()) {
            loadAutoIconsForUrl(els.bookmarkUrl.value.trim(), {
                desiredSrc: pendingAutoIconSelectionSrc,
                force: true
            });
        } else {
            setIconPreviewSource('');
            setAutoIconStatus('请输入网址以获取图标。');
        }
    }
}

function persistFolderFromForm(title, categoryId, targetFolderId, options = {}) {
    const keepFolderOpen = options.keepFolderOpen === true;
    const targetList = getBookmarkList(categoryId, targetFolderId);
    if (!targetList) {
        alert('未找到目标分类，保存失败');
        return;
    }
    let folderBookmark;
    let insertIndex = targetList.length;
    if (modalState.editingId) {
        const existingLoc = findBookmarkLocation(modalState.editingId);
        if (existingLoc?.bookmark.type !== 'folder') return;
        if (existingLoc.listRef === targetList) insertIndex = existingLoc.index;
        else if (!canPlaceBookmark(existingLoc.bookmark, targetFolderId)) return;
        folderBookmark = { ...existingLoc.bookmark, title };
        removeBookmarkAtLocation(existingLoc);
    } else {
        if (getFolderDepth(targetFolderId) >= 3) return;
        folderBookmark = {
            id: generateId('folder'),
            title,
            type: 'folder',
            url: '#',
            iconType: 'custom',
            icon: 'icons/default.svg',
            children: []
        };
    }
    normalizeFolderChildTitles(folderBookmark.title, folderBookmark.children);
    insertBookmarkToList(targetList, insertIndex, folderBookmark);
    // 文件夹创建/编辑是重要操作，立即保存
    saveData({ immediate: true });
    renderApp();
    refreshOpenFolderView();
    closeModals({ keepFolderOpen });
}

function setIconPreviewSource(src, { enableAutoFallbacks = false } = {}) {
    if (!els.iconPreview) return;
    // reset previous error handler to avoid stale fallbacks
    els.iconPreview.onerror = null;
    const resolvedSrc = resolveIconDisplayUrl(src);
    if (resolvedSrc) {
        attachIconErrorHandler(els.iconPreview);
        els.iconPreview.src = resolvedSrc;
        els.iconPreview.classList.remove('hidden');
    } else {
        els.iconPreview.removeAttribute('src');
        els.iconPreview.classList.add('hidden');
    }
}

function showCustomIconControls(show) {
    if (!els.customIconControls) return;
    if (show) {
        els.customIconControls.classList.remove('hidden');
        activateCustomIconTab(customIconMode || 'upload');
    } else {
        els.customIconControls.classList.add('hidden');
    }
}

function activateCustomIconTab(mode) {
    customIconMode = mode === 'swatch' ? 'swatch' : 'upload';
    Array.from(els.customIconTabs || []).forEach(tab => {
        tab.classList.toggle('active', tab.dataset.mode === customIconMode);
    });
    Array.from(els.customIconPanels || []).forEach(panel => {
        const isActive = panel.dataset.mode === customIconMode;
        panel.classList.toggle('hidden', !isActive);
    });
}

function bindCustomSwatchEvents() {
    Array.from(els.customIconTabs || []).forEach(tab => {
        tab.addEventListener('click', () => {
            activateCustomIconTab(tab.dataset.mode);
            if (customIconMode === 'swatch' && !selectedCustomIconSrc) {
                applySwatchIcon();
            }
        });
    });
    if (els.swatchApplyBtn) {
        els.swatchApplyBtn.addEventListener('click', () => {
            applySwatchIcon();
        });
    }
}

function applySwatchIcon() {
    const color = (els.swatchColor && els.swatchColor.value) || DEFAULT_SWATCH_COLOR;
    let text = deriveSwatchText();
    const icon = buildColorSwatchDataUrl(color, text);
    selectedCustomIconSrc = icon;
    customIconMode = 'swatch';
    activateCustomIconTab('swatch');
    setIconPreviewSource(icon);
}

function deriveSwatchText() {
    const manual = (els.swatchText && els.swatchText.value || '').trim();
    if (manual) return manual.slice(0, 4);
    const title = (els.bookmarkTitle && els.bookmarkTitle.value || '').trim();
    if (title) return title.slice(0, 2);
    const urlVal = (els.bookmarkUrl && els.bookmarkUrl.value || '').trim();
    if (urlVal) {
        try {
            const host = new URL(normalizeUrlInput(urlVal)).hostname.replace(/^www\./, '');
            if (host) return host.slice(0, 2);
        } catch (e) {
            // ignore
        }
    }
    return '';
}

function resetCustomIconState() {
    selectedCustomIconSrc = '';
    customIconMode = 'upload';
    if (els.customIconInput) {
        els.customIconInput.value = '';
    }
    if (els.swatchColor) {
        els.swatchColor.value = DEFAULT_SWATCH_COLOR;
    }
    if (els.swatchText) {
        els.swatchText.value = '';
    }
    activateCustomIconTab('upload');
}

function resetAutoIconSelection({ hideContainers = false } = {}) {
    autoIconLoadId++;
    lastAutoIconUrl = '';
    isFetchingAutoIcons = false;
    pendingAutoIconSelectionSrc = null;
    autoIconCandidates = [];
    selectedAutoIcon = null;
    if (els.iconResultsGrid) {
        els.iconResultsGrid.innerHTML = '';
    }
    if (hideContainers) {
        if (els.autoIconResults) {
            els.autoIconResults.classList.add('hidden');
        }
        if (els.autoIconControls) {
            els.autoIconControls.classList.add('hidden');
        }
    }
}

function ensureAutoIconContainersVisible() {
    if (els.autoIconResults) {
        els.autoIconResults.classList.remove('hidden');
    }
    if (els.autoIconControls) {
        els.autoIconControls.classList.remove('hidden');
    }
}

function setAutoIconStatus(message) {
    if (!els.iconResultsGrid) return;
    const status = document.createElement('div');
    status.className = 'icon-result-placeholder';
    status.textContent = message;
    els.iconResultsGrid.replaceChildren(status);
}

function renderAutoIconCandidates() {
    if (!els.iconResultsGrid) return;
    if (!autoIconCandidates.length) {
        setAutoIconStatus('暂时没有可用的图标。');
        return;
    }
    els.iconResultsGrid.innerHTML = '';
    autoIconCandidates.forEach((candidate, index) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'icon-result-item';
        if (selectedAutoIcon && selectedAutoIcon.src === candidate.src) {
            button.classList.add('selected');
        }

        const img = document.createElement('img');
        img.alt = candidate.label || 'icon candidate';
        const resolvedThumbSrc = resolveIconDisplayUrl(candidate.src);
        attachIconErrorHandler(img);
        img.src = resolvedThumbSrc;

        const meta = document.createElement('div');
        meta.className = 'meta';

        const label = document.createElement('span');
        label.textContent = candidate.label || '候选图标';

        const source = document.createElement('span');
        source.className = 'source';
        const sourceLabel = candidate.source || '未知来源';
        source.textContent = `${candidate.isSvg ? 'SVG · ' : ''}${sourceLabel}`;

        meta.appendChild(label);
        meta.appendChild(source);

        button.appendChild(img);
        button.appendChild(meta);
        button.onclick = () => selectAutoIcon(candidate.src);
        els.iconResultsGrid.appendChild(button);
    });
}

function selectAutoIcon(identifier) {
    if (!autoIconCandidates.length) return;
    let candidate = null;
    if (typeof identifier === 'number') {
        candidate = autoIconCandidates[identifier];
    } else if (typeof identifier === 'string') {
        candidate = autoIconCandidates.find(c => c.src === identifier);
    }
    if (!candidate) {
        candidate = autoIconCandidates[0];
    }
    selectedAutoIcon = { ...candidate, forUrl: lastAutoIconUrl };
    pendingAutoIconSelectionSrc = candidate.src;
    setIconPreviewSource(candidate.src, { enableAutoFallbacks: true });
    renderAutoIconCandidates();
}

/**
 * 编辑已有书签时，将已保存的图标渲染为静态候选列表（不在线获取）。
 */
function _showSavedIconsAsCandidates(bm) {
    const savedIcon = safeIconUrl(bm.icon);
    lastAutoIconUrl = normalizeUrlInput(bm.url);
    if (!savedIcon) {
        setAutoIconStatus('暂无已保存的图标，点击「重新获取图标」按钮以在线获取。');
        return;
    }
    autoIconCandidates = [{
        src: savedIcon,
        label: '当前图标',
        source: '已保存',
        isSvg: (savedIcon || '').endsWith('.svg')
    }];
    ensureAutoIconContainersVisible();
    selectAutoIcon(savedIcon);
}

let autoIconLoadId = 0;
async function loadAutoIconsForUrl(inputUrl, { desiredSrc = null, force = false } = {}) {
    const normalizedUrl = normalizeUrlInput(inputUrl);
    if (!normalizedUrl) {
        resetAutoIconSelection();
        setIconPreviewSource('');
        setAutoIconStatus('网址无效，无法获取图标。');
        return;
    }
    if (isFetchingAutoIcons && !force && normalizedUrl === lastAutoIconUrl) {
        return;
    }
    if (!force && normalizedUrl === lastAutoIconUrl && autoIconCandidates.length) {
        if (desiredSrc) {
            selectAutoIcon(desiredSrc);
        }
        return;
    }
    
    if (lastAutoIconUrl !== normalizedUrl) {
        resetAutoIconSelection();
        setIconPreviewSource('');
        desiredSrc = null;
    }
    const currentLoadId = ++autoIconLoadId;
    lastAutoIconUrl = normalizedUrl;
    isFetchingAutoIcons = true;
    ensureAutoIconContainersVisible();
    setAutoIconStatus('正在获取图标...');
    const showFailure = message => {
        if (selectedAutoIcon) {
            renderAutoIconCandidates();
            showToast('未获取到新图标，已保留原图标');
        } else {
            setAutoIconStatus(message);
        }
    };
    try {
        const urlObj = new URL(normalizedUrl);
        const candidates = await fetchIconCandidates(urlObj);
        
        // 检查是否有更新的请求覆盖了当前请求
        if (currentLoadId !== autoIconLoadId || normalizedUrl !== normalizeUrlInput(els.bookmarkUrl.value)) {
            return; // 这个请求已过时
        }
        
        if (!candidates.length) {
            showFailure('未找到图标，请尝试自定义上传。');
            return;
        }
        autoIconCandidates = prioritizeIconCandidates(candidates);
        if (desiredSrc && autoIconCandidates.some(c => c.src === desiredSrc)) {
            selectAutoIcon(desiredSrc);
        } else {
            selectAutoIcon(0);
        }
    } catch (error) {
        // 检查是否有更新的请求覆盖了当前请求
        if (currentLoadId !== autoIconLoadId) {
            return;
        }
        console.error('获取图标失败', error);
        showFailure('获取图标失败，请稍后重试或改用自定义图片。');
    } finally {
        if (currentLoadId === autoIconLoadId) {
            isFetchingAutoIcons = false;
        }
    }
}

function normalizeUrlInput(input) {
    if (typeof input !== 'string') return '';
    const value = input.trim();
    if (!value || /^[/?#]/.test(value)) return '';
    if (/^https?:\/\//i.test(value)) return httpUrl(value)?.href || '';
    if (/^(?:javascript|vbscript|data|file|blob|ftp|https?):/i.test(value)) return '';
    if (/^[a-z][a-z\d+.-]*:/i.test(value) && !/^[\w.-]+:\d+(?:[/?#]|$)/.test(value)) return '';
    return httpUrl(`https://${value}`)?.href || '';
}

// ======================== Comprehensive Favicon Fetching ========================

/**
 * Parse the "sizes" attribute from <link> tags.
 * e.g. "32x32", "48x48 64x64", "any" → returns the largest dimension or null.
 */
function _parseSizesAttr(s) {
    if (!s) return null;
    s = s.trim().toLowerCase();
    if (s === 'any') return null;
    let best = null;
    for (const part of s.split(/\s+/)) {
        const m = part.match(/^(\d+)[xX](\d+)$/);
        if (m) {
            const side = Math.max(parseInt(m[1], 10), parseInt(m[2], 10));
            best = best === null ? side : Math.max(best, side);
        }
    }
    return best;
}

/**
 * Safe fetch helper — returns null on failure instead of throwing.
 */
async function _safeFetch(url, options = {}) {
    const controller = new AbortController();
    const timerId = setTimeout(() => controller.abort(), options.timeout || NETWORK_FETCH_TIMEOUT);
    try {
        return await fetch(url, {
            signal: controller.signal,
            credentials: 'omit',
            redirect: 'follow',
            ...options,
        });
    } catch (_) {
        return null;
    } finally {
        clearTimeout(timerId);
    }
}

/**
 * Fetch text content from URL; returns { text, finalUrl, contentType } or null.
 */
async function _fetchText(url) {
    const generation = sessionGeneration;
    const resp = await _safeFetch(url);
    if (resp && resp.ok) {
        const ct = resp.headers.get('Content-Type') || '';
        const text = await resp.text();
        return { text, finalUrl: resp.url, contentType: ct };
    }
    // Fallback: use backend proxy to bypass CORS and preserve redirect final URL.
    if (generation !== sessionGeneration) return null;
    return fetchExternalTextViaProxy(url);
}

function sameOriginUrl(value, base) {
    const parsed = httpUrl(value, base);
    return parsed && parsed.origin === new URL(base).origin ? parsed.href : null;
}

// ----- HTML <link> / <meta> parsing -----

function _collectFromHtml(baseUrl, html) {
    const candidates = [];
    let manifestUrl = null;
    let browserconfigUrl = null;

    const parser = new DOMParser();
    const doc = parser.parseFromString(html, 'text/html');

    // 1) <link rel="..." href="...">
    for (const link of doc.querySelectorAll('link[href]')) {
        const rel = (link.getAttribute('rel') || '').toLowerCase();
        const href = link.getAttribute('href');
        if (!href) continue;

        // manifest
        if (rel.includes('manifest') && !manifestUrl) {
            manifestUrl = sameOriginUrl(href, baseUrl);
            continue;
        }

        // icon-related rels
        const isIcon = /icon|shortcut|apple-touch|mask-icon|fluid-icon/.test(rel);
        if (!isIcon) continue;

        const sizesHint = _parseSizesAttr(link.getAttribute('sizes'));
        const fullUrl = httpUrl(href, baseUrl)?.href;
        if (!fullUrl) continue;

        let priority = 50;
        if (rel.includes('apple-touch')) priority = 55; // apple-touch-icon 通常是高分辨率 PNG
        else if (rel.includes('mask-icon')) priority = 40;
        else if (rel.includes('shortcut')) priority = 48;

        const isSvg = /\.svg(\?|$)/i.test(fullUrl) || rel.includes('mask-icon');
        const ext = _urlExt(fullUrl);
        candidates.push({
            src: fullUrl,
            label: `${rel} ${sizesHint ? sizesHint + 'px' : ''}`.trim(),
            source: 'HTML',
            rel,
            sizesHint,
            priority,
            isSvg,
            ext,
        });
    }

    // 2) <meta name="msapplication-TileImage" content="...">
    for (const meta of doc.querySelectorAll('meta[name]')) {
        const name = (meta.getAttribute('name') || '').toLowerCase();
        const content = meta.getAttribute('content');
        if (!content) continue;
        if (name === 'msapplication-tileimage') {
            const fullUrl = httpUrl(content, baseUrl)?.href;
            if (!fullUrl) continue;
            candidates.push({
                src: fullUrl,
                label: 'msapplication-TileImage',
                source: 'HTML meta',
                rel: 'msapplication-tileimage',
                sizesHint: null,
                priority: 35,
                ext: _urlExt(fullUrl),
            });
        }
        if (name === 'msapplication-config') {
            browserconfigUrl = sameOriginUrl(content, baseUrl);
        }
    }

    return { candidates, manifestUrl, browserconfigUrl };
}

// ----- manifest.json / site.webmanifest -----

function _collectFromManifest(manifestUrl, manifestText) {
    const out = [];
    let data;
    try { data = JSON.parse(manifestText); } catch (_) { return out; }

    const icons = Array.isArray(data?.icons) ? data.icons : [];
    for (const ic of icons) {
        const fullUrl = httpUrl(ic?.src, manifestUrl)?.href;
        if (!fullUrl) continue;
        const sizesHint = _parseSizesAttr(textField(ic.sizes));
        const purpose = textField(ic.purpose).toLowerCase();
        let priority = 52;
        if (purpose.includes('maskable')) priority = 51;
        const ext = _urlExt(fullUrl);
        out.push({
            src: fullUrl,
            label: `manifest ${sizesHint ? sizesHint + 'px' : ''}`.trim(),
            source: 'Manifest',
            rel: 'manifest-icon',
            sizesHint,
            priority,
            isSvg: ext === '.svg',
            ext,
        });
    }
    return out;
}

// ----- browserconfig.xml -----

function _collectFromBrowserconfig(baseUrl, xmlText) {
    const out = [];
    let doc;
    try {
        doc = new DOMParser().parseFromString(xmlText, 'application/xml');
    } catch (_) { return out; }
    if (!doc || doc.querySelector('parsererror')) return out;

    // Match elements like square150x150logo, TileImage, etc.
    const walker = doc.createTreeWalker(doc, NodeFilter.SHOW_ELEMENT);
    while (walker.nextNode()) {
        const el = walker.currentNode;
        const tag = el.localName.toLowerCase();
        if (!tag.endsWith('logo') && !tag.includes('tileimage')) continue;
        const src = el.getAttribute('src') || el.textContent;
        if (!src) continue;
        const fullUrl = httpUrl(src, baseUrl)?.href;
        if (!fullUrl) continue;
        const m = tag.match(/(\d{2,4})x\1/);
        const sizesHint = m ? parseInt(m[1], 10) : null;
        const ext = _urlExt(fullUrl);
        out.push({
            src: fullUrl,
            label: `browserconfig ${tag}`,
            source: 'Browserconfig',
            rel: 'browserconfig',
            sizesHint,
            priority: 30,
            isSvg: ext === '.svg',
            ext,
        });
    }
    return out;
}

// ----- Common well-known paths -----

const _COMMON_ICON_PATHS = [
    '/apple-touch-icon.png',
    '/apple-touch-icon-precomposed.png',
    '/android-chrome-512x512.png',
    '/android-chrome-192x192.png',
    '/favicon.png',
    '/favicon-32x32.png',
    '/favicon-16x16.png',
    '/favicon.ico',
];

function _collectCommonPaths(origin) {
    return _COMMON_ICON_PATHS.map(p => {
        const fullUrl = origin + p;
        const ext = _urlExt(fullUrl);
        return {
            src: fullUrl,
            label: p.slice(1),
            source: '常见路径',
            rel: 'common',
            sizesHint: null,
            priority: 10,
            isSvg: ext === '.svg',
            ext,
        };
    });
}

// ----- 3rd-party favicon services (as low-priority fallback) -----

function _collectThirdPartyFallbacks(hostname, origin) {
    const enc = encodeURIComponent(hostname);
    const encOrigin = encodeURIComponent(origin);
    return [
        {
            src: `https://www.google.com/s2/favicons?domain=${enc}&sz=256`,
            label: 'Google S2 256px',
            source: 'Google',
            rel: 'third-party',
            sizesHint: 256,
            priority: 5,
            ext: '.png',
        },
        {
            src: `https://t3.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&url=${encOrigin}&size=256`,
            label: 'GStatic 256px',
            source: 'Google',
            rel: 'third-party',
            sizesHint: 256,
            priority: 4,
            ext: '.png',
        },
        {
            src: `https://www.google.com/s2/favicons?domain=${enc}&sz=128`,
            label: 'Google S2 128px',
            source: 'Google',
            rel: 'third-party',
            sizesHint: 128,
            priority: 3,
            ext: '.png',
        },
        {
            src: `https://icons.duckduckgo.com/ip3/${hostname}.ico`,
            label: 'DuckDuckGo ICO',
            source: 'DuckDuckGo',
            rel: 'third-party',
            sizesHint: null,
            priority: 2,
            ext: '.ico',
        },
    ];
}

// ----- Utility: extract extension from URL -----

function _urlExt(url) {
    try {
        const pathname = new URL(url).pathname;
        const dot = pathname.lastIndexOf('.');
        if (dot === -1) return '';
        return pathname.slice(dot).toLowerCase().split('?')[0];
    } catch (_) {
        return '';
    }
}

// ----- Probe image dimensions by loading it -----

function _probeImageSize(url) {
    return new Promise(resolve => {
        const img = new Image();
        const timer = setTimeout(() => {
            img.onload = img.onerror = null;
            resolve(null);
        }, NETWORK_FETCH_TIMEOUT);
        img.onload = () => {
            clearTimeout(timer);
            resolve({ width: img.naturalWidth, height: img.naturalHeight });
        };
        img.onerror = () => {
            clearTimeout(timer);
            resolve(null);
        };
        img.src = url;
    });
}

// ======================== Main entry: fetchIconCandidates ========================

async function fetchIconCandidates(urlObj) {
    if (!/^https?:$/.test(urlObj.protocol)) return [];
    const generation = sessionGeneration;
    const pageResult = await _fetchText(urlObj.href);
    if (generation !== sessionGeneration) return [];
    const page = httpUrl(pageResult?.finalUrl) || urlObj;
    const parsed = pageResult?.text ? _collectFromHtml(page.href, pageResult.text) : { candidates: [] };
    const allCandidates = [...parsed.candidates, ..._collectCommonPaths(page.origin)];
    const manifests = parsed.manifestUrl ? [parsed.manifestUrl] : [`${page.origin}/site.webmanifest`, `${page.origin}/manifest.json`];
    for (const url of manifests) {
        if (generation !== sessionGeneration) return [];
        const manifest = await _fetchText(url);
        if (manifest?.text.trim().startsWith('{')) {
            allCandidates.push(..._collectFromManifest(manifest.finalUrl || url, manifest.text));
            break;
        }
    }

    if (generation !== sessionGeneration) return [];
    const configUrl = parsed.browserconfigUrl || `${page.origin}/browserconfig.xml`;
    const config = await _fetchText(configUrl);
    if (config?.text.toLowerCase().includes('<browserconfig')) {
        allCandidates.push(..._collectFromBrowserconfig(config.finalUrl || configUrl, config.text));
    }

    if (generation !== sessionGeneration) return [];
    const original = await probeIconCandidates(allCandidates);
    if (original.length || generation !== sessionGeneration) return original;
    return probeIconCandidates(_collectThirdPartyFallbacks(page.hostname, page.origin));
}

async function probeIconCandidates(allCandidates) {
    const uniq = new Map();
    for (const c of allCandidates) {
        if (c.isSvg || c.ext === '.svg') continue;
        const existing = uniq.get(c.src);
        if (!existing || c.priority > existing.priority) {
            uniq.set(c.src, c);
        }
    }
    let dedupedList = Array.from(uniq.values());

    // Limit to a reasonable number before probing
    if (dedupedList.length > 40) {
        dedupedList.sort((a, b) => (b.priority || 0) - (a.priority || 0));
        dedupedList = dedupedList.slice(0, 40);
    }

    // Step 7: probe image sizes in parallel (best-effort)
    const probeResults = await Promise.all(
        dedupedList.map(async c => {
            const size = await _probeImageSize(c.src);
            if (size) {
                c.probeWidth = size.width;
                c.probeHeight = size.height;
                // Update sizesHint with actual probed size
                const maxSide = Math.max(size.width, size.height);
                if (!c.sizesHint || maxSide > c.sizesHint) {
                    c.sizesHint = maxSide;
                }
                // Generate label with actual size
                c.label = `${c.label || c.source} ${size.width}×${size.height}`;
            }
            return c;
        })
    );

    return probeResults.filter(candidate => candidate.probeWidth && candidate.probeHeight);
}

// ======================== Icon selection & sorting ========================

/**
 * Sort candidates: highest resolution first, PNG prioritized.
 * Scoring: actual probed pixel area > sizesHint area > priority.
 * PNG gets a bonus; SVG gets a penalty for default selection (still shown in list).
 */
function prioritizeIconCandidates(list) {
    return [...list].sort((a, b) => {
        // --- format bonus: PNG > ICO/WEBP > others > SVG ---
        const fmtScore = (c) => {
            const ext = (c.ext || '').toLowerCase();
            if (ext === '.png') return 100;
            if (ext === '.ico') return 60;
            if (ext === '.webp') return 50;
            if (ext === '.jpg' || ext === '.jpeg') return 40;
            if (ext === '.gif') return 30;
            if (ext === '.svg' || c.isSvg) return 10;
            // Unknown ext but probed successfully — treat like PNG
            if (c.probeWidth) return 80;
            return 20;
        };

        // --- resolution score ---
        const resScore = (c) => {
            if (c.probeWidth && c.probeHeight) {
                return c.probeWidth * c.probeHeight;
            }
            if (c.sizesHint) return c.sizesHint * c.sizesHint;
            return 0;
        };

        const fmtA = fmtScore(a), fmtB = fmtScore(b);
        const resA = resScore(a), resB = resScore(b);

        // Primary: resolution (highest first)
        if (resA !== resB) return resB - resA;
        // Secondary: format (PNG first)
        if (fmtA !== fmtB) return fmtB - fmtA;
        // Tertiary: original priority
        return (b.priority || 0) - (a.priority || 0);
    });
}

function openSettingsModal() {
    // 打开设置时退出批量选择模式
    if (batchSelectState.enabled) {
        toggleBatchSelectMode(false);
    }
    
    if (els.bgSettingsPanel) {
        els.bgSettingsPanel.classList.add('hidden');
    }
    if (els.toggleBgSettingsBtn) {
        els.toggleBgSettingsBtn.textContent = '设置背景';
    }
    pendingStorageMode = appSettings.storageMode || STORAGE_MODES.BROWSER;
    populateSettingsForm();
    Array.from(els.storageModeRadios || []).forEach(radio => {
        radio.checked = radio.value === appSettings.storageMode;
    });
    updateStorageInfoVisibility(pendingStorageMode);
    // 刷新图标缓存诊断状态
    auditIconCacheStatus();
    if (els.settingsModal) {
        animateModalVisibility(els.settingsModal, { open: true });
    }
}

function closeSettingsModal() {
    return animateModalVisibility(els.settingsModal, { open: false });
}

async function handleStorageModeChange(mode) {
    pendingStorageMode = LOCAL_ONLY_MODE ? STORAGE_MODES.BROWSER : mode;
    updateStorageInfoVisibility(pendingStorageMode);
}

// ---- 数据备份与恢复 ----

function formatBackupTime(timestamp) {
    const date = new Date(timestamp * 1000);
    return date.toLocaleString('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit'
    });
}

function formatTimeAgo(timestamp) {
    const now = Math.floor(Date.now() / 1000);
    const diff = now - timestamp;
    if (diff < 60) return '刚刚';
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
    return `${Math.floor(diff / 86400)} 天前`;
}

async function loadBackupList() {
    const container = document.getElementById('backupListContainer');
    const list = document.getElementById('backupList');
    if (!container || !list) return;

    const generation = sessionGeneration;
    const status = (message, className = 'backup-empty') => {
        const paragraph = document.createElement('p');
        paragraph.className = className;
        paragraph.textContent = message;
        list.replaceChildren(paragraph);
    };
    container.classList.remove('hidden');
    status('加载中…', 'tips');

    try {
        const response = await fetchWithTimeout('/api/storage/backups', {}, 10000);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        const data = await response.json();
        if (generation !== sessionGeneration) return;
        if (!data.ok || !Array.isArray(data.backups)) {
            throw new Error(data.error || '获取备份列表失败');
        }
        const backups = data.backups.filter(entry => Number.isSafeInteger(entry?.id) && entry.id > 0);
        if (backups.length === 0) {
            status('暂无备份记录。系统会在每次修改数据时自动创建备份。');
            return;
        }
        list.replaceChildren();
        for (const backup of backups) {
            const row = document.createElement('div');
            row.className = 'backup-item';
            row.dataset.backupId = String(backup.id);
            const time = document.createElement('span');
            time.className = 'backup-item-time';
            time.textContent = formatBackupTime(backup.created_at);
            const ago = document.createElement('span');
            ago.className = 'backup-item-ago';
            ago.textContent = formatTimeAgo(backup.created_at);
            time.appendChild(ago);
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'btn-restore';
            button.dataset.backupId = String(backup.id);
            button.textContent = '恢复';
            button.addEventListener('click', () => restoreFromBackup(backup.id));
            row.append(time, button);
            list.appendChild(row);
        }
    } catch (err) {
        if (generation !== sessionGeneration) return;
        console.error('加载备份列表失败:', err);
        status('加载备份列表失败：' + (err.message || '未知错误'));
    }
}

async function restoreFromBackup(backupId) {
    if (importing) return;
    if (!confirm('确定要恢复到该备份吗？\n\n当前数据会先自动备份，然后恢复到选定的备份版本。恢复后页面将自动刷新。')) {
        return;
    }
    const generation = sessionGeneration;
    setImporting(true);
    try {
        await requireSavedData();
        if (generation !== sessionGeneration) return;
        showToast('正在恢复备份…');
        const response = await fetchWithTimeout('/api/storage/restore', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ backupId })
        }, 30000);
        if (!response.ok) {
            const errData = await response.json().catch(() => ({}));
            throw new Error(errData.error || `HTTP ${response.status}`);
        }
        const data = await response.json();
        if (!data.ok) {
            throw new Error(data.error || '恢复失败');
        }
        if (generation !== sessionGeneration) return;
        _dataFromServer = false;
        location.reload();
    } catch (err) {
        if (generation !== sessionGeneration) return;
        setImporting(false);
        console.error('恢复备份失败:', err);
        alert('恢复失败：' + (err.message || '未知错误'));
    }
}

async function exportDataAsFile() {
    if (importing) return;
    const generation = sessionGeneration;
    try {
        const exportBtn = els.exportDataBtn;
        if (exportBtn) {
            exportBtn.disabled = true;
            exportBtn.textContent = '导出中…';
        }
        await requireSavedData();
        if (generation !== sessionGeneration) return;
        const local = api.isLocalExtension();
        let blob;
        if (local) {
            blob = new Blob([JSON.stringify(snapshotItems(appData, appSettings))], { type: 'application/json' });
        } else {
            const response = await fetchWithTimeout('/api/export', { method: 'POST', body: '{}' }, 60000);
            if (!response.ok) {
                const errData = await response.json().catch(() => ({}));
                throw new Error(errData.error || `HTTP ${response.status}`);
            }
            blob = await response.blob();
        }
        if (generation !== sessionGeneration) return;
        const url = URL.createObjectURL(blob);
        const download = document.createElement('a');
        const dateStr = new Date().toISOString().split('T')[0];
        download.href = url;
        download.download = `WebNav-backup-${dateStr}.${local ? 'json' : 'zip'}`;
        document.body.appendChild(download);
        download.click();
        download.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
        console.error('导出失败:', error);
        alert('导出失败：' + (error.message || '未知错误'));
    } finally {
        if (els.exportDataBtn) {
            els.exportDataBtn.disabled = false;
            els.exportDataBtn.textContent = '导出数据';
        }
    }
}

async function handleImportDataFile(file, source = IMPORT_SOURCES.EDGE_TAB, mode = IMPORT_MODES.MERGE) {
    if (importing || !_dataFromServer || !Object.values(IMPORT_MODES).includes(mode)) return;
    const generation = sessionGeneration;
    const isZip = source === IMPORT_SOURCES.EDGE_TAB && (/\.zip$/i.test(file.name) || file.type === 'application/zip');
    setImporting(true);
    try {
        await requireSavedData();
        if (generation !== sessionGeneration) return;
        showToast('正在导入…');
        if (isZip) {
            const query = new URLSearchParams({ mode });
            if (currentUser) query.set('expectedUserId', currentUser.id);
            const response = await fetchWithTimeout(`/api/import?${query}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/zip' },
                body: file
            }, 120000);
            const result = await response.json().catch(() => null);
            if (generation !== sessionGeneration) return;
            if (!response.ok || !result?.ok) throw new Error(result?.error || `HTTP ${response.status}`);
            _dataFromServer = false;
            if (!await loadData()) return;
            showToast(`导入成功（${result.stats?.iconsImported || 0} 个图标已入库）`);
        } else {
            const content = await file.text();
            if (generation !== sessionGeneration) return;
            let parsed;
            let engine;
            if (source === IMPORT_SOURCES.EDGE_BOOKMARK) parsed = parseEdgeBookmarkHtml(content);
            else if (source === IMPORT_SOURCES.SAFARI_BOOKMARK) parsed = parseSafariBookmarkHtml(content);
            else if (source === IMPORT_SOURCES.WETAB) parsed = parseWeTabData(JSON.parse(content));
            else {
                const raw = JSON.parse(content);
                parsed = parseLegacyOrCurrentJson(raw);
                engine = raw?.[STORAGE_KEYS.SETTINGS]?.searchEngine;
            }
            const incoming = parseMyLocalNewTabData(parsed);
            if (!incoming?.categories.length) throw new Error('无法识别导航数据');
            const data = mode === IMPORT_MODES.OVERWRITE ? incoming : mergeImportedData(appData, incoming);
            const settings = mergeSettingsWithDefaults({
                searchEngine: engine ?? appSettings.searchEngine,
                background: data.background ?? appSettings.background,
                uiOpacity: data.uiOpacity ?? appSettings.uiOpacity
            });
            const staged = snapshotItems(data, settings);
            await saveData({ immediate: true, staged });
            if (generation !== sessionGeneration) return;
            appSettings = settings;
            appData = staged[STORAGE_KEYS.DATA];
            showToast('导入成功');
        }
        await renderSnapshot();
        if (generation !== sessionGeneration) return;
        closeSettingsModal();
        cleanupOrphanAssets();
    } catch (err) {
        if (generation === sessionGeneration) alert('导入失败：' + (err.message || '无法解析文件'));
        return;
    } finally {
        if (generation === sessionGeneration) setImporting(false);
    }
    if (!isZip) await warmIconCacheForBookmarks();
}

/**
 * 解析旧版 JSON 导出数据或从 ZIP 中手动提取的 data.json。
 * 支持两种结构：
 *   1. 旧版直接格式: { categories: [...], activeCategory: '...', background: {...}, uiOpacity: 1 }
 *   2. 新版 storage dump 格式: { MyLocalNewTabData: { categories: [...], ... }, MyLocalNewTabSettings: {...} }
 * 返回标准化后的 appData 结构，或 null 表示格式无法识别。
 */
function parseLegacyOrCurrentJson(raw) {
    if (!raw || typeof raw !== 'object') return null;

    // Case 1: New-format storage dump — { MyLocalNewTabData: {...} }
    if (raw[STORAGE_KEYS.DATA] && typeof raw[STORAGE_KEYS.DATA] === 'object') {
        const innerData = raw[STORAGE_KEYS.DATA];
        const normalized = { ...innerData };
        if (normalized && raw[STORAGE_KEYS.SETTINGS] && typeof raw[STORAGE_KEYS.SETTINGS] === 'object') {
            // Also apply settings from the dump (search engine, etc.)
            const importedSettings = raw[STORAGE_KEYS.SETTINGS];
            if (importedSettings.background) {
                normalized.background = normalizeBackgroundSettings(importedSettings.background);
            }
            if (importedSettings.uiOpacity !== undefined) {
                normalized.uiOpacity = normalizeUiOpacity(importedSettings.uiOpacity);
            }
        }
        return normalized;
    }

    // Case 2: Legacy direct format — { categories: [...], activeCategory: '...' }
    if (Array.isArray(raw.categories)) {
        return raw;
    }

    return null;
}

/**
 * 解析 Edge/Chrome 导出的 Netscape Bookmark HTML 文件
 * 结构说明：
 * - PERSONAL_TOOLBAR_FOLDER="true" 的 H3 是"收藏夹栏"
 * - 其他顶级文件夹/书签都属于隐含的"其他收藏夹"
 */
function parseEdgeBookmarkHtml(htmlContent) {
    if (!htmlContent || typeof htmlContent !== 'string') return null;
    
    // 检查是否为 Netscape Bookmark 格式
    if (!htmlContent.includes('NETSCAPE-Bookmark-file-1') && !htmlContent.includes('<DL>')) {
        return null;
    }
    
    const parser = new DOMParser();
    const doc = parser.parseFromString(htmlContent, 'text/html');
    
    // 找到根 DL 元素
    const rootDL = doc.querySelector('DL');
    if (!rootDL) return null;
    
    const categories = [];
    let toolbarCategory = null;
    let otherBookmarks = [];
    
    // 遍历根 DL 的直接子 DT 元素
    const topLevelDTs = Array.from(rootDL.children).filter(el => el.tagName === 'DT');
    
    for (const dt of topLevelDTs) {
        const h3 = dt.querySelector(':scope > H3');
        const a = dt.querySelector(':scope > A');
        
        if (h3) {
            // 这是一个文件夹
            const isToolbar = h3.getAttribute('PERSONAL_TOOLBAR_FOLDER') === 'true';
            const folderName = h3.textContent.trim() || '未命名文件夹';
            const subDL = dt.querySelector(':scope > DL');
            const bookmarks = subDL ? parseBookmarkDL(subDL) : [];
            
            if (isToolbar) {
                // 收藏夹栏
                toolbarCategory = {
                    id: generateId('cat'),
                    name: folderName,
                    bookmarks
                };
            } else {
                // 其他顶级文件夹 → 归入"其他收藏夹"
                if (bookmarks.length > 0) {
                    // 创建一个文件夹书签
                    const folderBookmark = {
                        id: generateId('folder'),
                        title: folderName,
                        type: 'folder',
                        iconType: 'custom',
                        icon: buildColorSwatchDataUrl('#6b7280', folderName.slice(0, 2)),
                        children: bookmarks
                    };
                    otherBookmarks.push(folderBookmark);
                }
            }
        } else if (a) {
            // 顶级链接书签 → 归入"其他收藏夹"
            const bookmark = parseBookmarkAnchor(a);
            if (bookmark) {
                otherBookmarks.push(bookmark);
            }
        }
    }
    
    // 添加收藏夹栏分类
    if (toolbarCategory) {
        categories.push(toolbarCategory);
    }
    
    // 添加"其他收藏夹"分类（如果有内容）
    if (otherBookmarks.length > 0) {
        categories.push({
            id: generateId('cat'),
            name: '其他收藏夹',
            bookmarks: otherBookmarks
        });
    }
    
    if (!categories.length) return null;
    
    return {
        activeCategory: categories[0].id,
        categories
    };
}

/**
 * 递归解析 DL 元素中的书签和文件夹
 */
function parseBookmarkDL(dlElement) {
    if (!dlElement) return [];
    
    const bookmarks = [];
    const dts = Array.from(dlElement.children).filter(el => el.tagName === 'DT');
    
    for (const dt of dts) {
        const h3 = dt.querySelector(':scope > H3');
        const a = dt.querySelector(':scope > A');
        
        if (h3) {
            // 子文件夹
            const folderName = h3.textContent.trim() || '未命名文件夹';
            const subDL = dt.querySelector(':scope > DL');
            const children = subDL ? parseBookmarkDL(subDL) : [];
            
            if (children.length > 0) {
                const folderBookmark = {
                    id: generateId('folder'),
                    title: folderName,
                    type: 'folder',
                    iconType: 'custom',
                    icon: buildColorSwatchDataUrl('#6b7280', folderName.slice(0, 2)),
                    children
                };
                bookmarks.push(folderBookmark);
            }
        } else if (a) {
            const bookmark = parseBookmarkAnchor(a);
            if (bookmark) {
                bookmarks.push(bookmark);
            }
        }
    }
    
    return bookmarks;
}

/**
 * 解析单个书签 A 元素
 */
function parseBookmarkAnchor(anchorElement) {
    if (!anchorElement) return null;
    
    const href = anchorElement.getAttribute('HREF');
    const url = normalizeUrlInput(href);
    if (!url) return null;
    
    const title = anchorElement.textContent.trim() || url;
    const iconAttr = anchorElement.getAttribute('ICON');
    
    // 如果有内嵌的 base64 图标，使用它
    let iconType = 'favicon';
    let icon = '';
    
    if (iconAttr && isBitmapDataUrl(iconAttr)) {
        iconType = 'custom';
        icon = iconAttr;
    } else {
        const meta = generateHighResIconMeta(url);
        icon = meta.icon;
    }
    
    return {
        id: generateId('bm'),
        title,
        url,
        iconType,
        icon
    };
}

/**
 * 解析 Safari 导出的 Netscape Bookmark HTML 文件
 * Safari 书签结构说明：
 * - "个人收藏" - Safari 的收藏夹栏（类似 Edge 的收藏夹栏）
 * - "书签菜单" - Safari 的书签菜单
 * - "阅读列表" - Safari 特有的阅读列表（id="com.apple.ReadingList"）
 * - 顶级书签 - 不在任何文件夹中的书签
 */
function parseSafariBookmarkHtml(htmlContent) {
    if (!htmlContent || typeof htmlContent !== 'string') return null;
    
    // 检查是否为 Netscape Bookmark 格式
    if (!htmlContent.includes('NETSCAPE-Bookmark-file-1') && !htmlContent.includes('<DL>')) {
        return null;
    }
    
    const parser = new DOMParser();
    const doc = parser.parseFromString(htmlContent, 'text/html');
    
    // 找到根 DL 元素
    const rootDL = doc.querySelector('DL');
    if (!rootDL) return null;
    
    const categories = [];
    let readingListBookmarks = [];
    let topLevelBookmarks = [];
    
    // 遍历根 DL 的直接子 DT 元素
    const topLevelDTs = Array.from(rootDL.children).filter(el => el.tagName === 'DT');
    
    for (const dt of topLevelDTs) {
        const h3 = dt.querySelector(':scope > H3');
        const a = dt.querySelector(':scope > A');
        
        if (h3) {
            // 这是一个文件夹
            const folderId = h3.getAttribute('id') || '';
            const folderName = h3.textContent.trim() || '未命名文件夹';
            const subDL = dt.querySelector(':scope > DL');
            const bookmarks = subDL ? parseSafariBookmarkDL(subDL) : [];
            
            // 检查是否是阅读列表（Safari 特有）
            if (folderId === 'com.apple.ReadingList') {
                // 将阅读列表作为单独的分类
                if (bookmarks.length > 0) {
                    categories.push({
                        id: generateId('cat'),
                        name: '阅读列表',
                        bookmarks
                    });
                }
            } else if (folderName === '个人收藏' || folderName === '收藏夹') {
                // Safari 的"个人收藏"文件夹 - 作为主分类
                if (bookmarks.length > 0) {
                    categories.unshift({
                        id: generateId('cat'),
                        name: folderName,
                        bookmarks
                    });
                }
            } else if (folderName === '书签菜单') {
                // Safari 的"书签菜单" - 作为单独分类
                if (bookmarks.length > 0) {
                    categories.push({
                        id: generateId('cat'),
                        name: folderName,
                        bookmarks
                    });
                }
            } else {
                // 其他顶级文件夹 - 作为单独的分类
                if (bookmarks.length > 0) {
                    categories.push({
                        id: generateId('cat'),
                        name: folderName,
                        bookmarks
                    });
                }
            }
        } else if (a) {
            // 顶级链接书签
            const bookmark = parseBookmarkAnchor(a);
            if (bookmark) {
                topLevelBookmarks.push(bookmark);
            }
        }
    }
    
    // 将顶级书签添加为"未分类书签"分类
    if (topLevelBookmarks.length > 0) {
        categories.push({
            id: generateId('cat'),
            name: '未分类书签',
            bookmarks: topLevelBookmarks
        });
    }
    
    if (!categories.length) return null;
    
    return {
        activeCategory: categories[0].id,
        categories
    };
}

/**
 * 递归解析 Safari 书签 DL 元素中的书签和文件夹
 */
function parseSafariBookmarkDL(dlElement) {
    if (!dlElement) return [];
    
    const bookmarks = [];
    const dts = Array.from(dlElement.children).filter(el => el.tagName === 'DT');
    
    for (const dt of dts) {
        const h3 = dt.querySelector(':scope > H3');
        const a = dt.querySelector(':scope > A');
        
        if (h3) {
            // 子文件夹
            const folderName = h3.textContent.trim() || '未命名文件夹';
            const subDL = dt.querySelector(':scope > DL');
            const children = subDL ? parseSafariBookmarkDL(subDL) : [];
            
            if (children.length > 0) {
                const folderBookmark = {
                    id: generateId('folder'),
                    title: folderName,
                    type: 'folder',
                    iconType: 'custom',
                    icon: buildColorSwatchDataUrl('#6b7280', folderName.slice(0, 2)),
                    children
                };
                bookmarks.push(folderBookmark);
            }
        } else if (a) {
            const bookmark = parseBookmarkAnchor(a);
            if (bookmark) {
                bookmarks.push(bookmark);
            }
        }
    }
    
    return bookmarks;
}

function textField(value, fallback = '') {
    return typeof value === 'string' || Number.isFinite(value) ? String(value).trim() || fallback : fallback;
}

function uniqueId(value, prefix, used) {
    let id = textField(value);
    while (!id || used.has(id)) id = generateId(prefix);
    used.add(id);
    return id;
}

function parseMyLocalNewTabData(raw, { stored = false } = {}) {
    if (!raw || !Array.isArray(raw.categories)) return null;
    const used = new Set();
    const categories = raw.categories.map((cat, index) => {
        const bookmarks = stored && cat && cat.bookmarks == null ? [] : cat?.bookmarks;
        if (!Array.isArray(bookmarks)) throw new Error('分类缺少书签列表');
        return {
            id: uniqueId(cat.id, 'cat', used),
            name: textField(cat.name, `分类${index + 1}`),
            bookmarks: bookmarks.map(bookmark => normalizeNativeBookmark(bookmark, used)).filter(Boolean)
        };
    });
    const active = textField(raw.activeCategory);
    const activeCategory = categories.some(category => category.id === active) ? active : categories[0]?.id || null;
    const result = { categories, activeCategory };
    const background = extractBackgroundFromData(raw);
    if (background) result.background = background;
    if (raw.uiOpacity != null) result.uiOpacity = normalizeUiOpacity(raw.uiOpacity);
    return result;
}

function normalizeNativeBookmark(bm, used = new Set()) {
    if (!bm || typeof bm !== 'object' || Array.isArray(bm)) return null;
    const title = textField(bm.title, textField(bm.name));
    const icon = typeof bm.icon === 'string' && bm.icon.startsWith('data:image/svg+xml,')
        ? (migrateSwatchIcon(bm.icon) || safeIconUrl(bm.icon)) : safeIconUrl(bm.icon);
    if (bm.type === 'folder') {
        if (!Array.isArray(bm.children)) return null;
        const folder = {
            id: uniqueId(bm.id, 'folder', used),
            title: title || '未命名文件夹',
            type: 'folder',
            icon,
            iconType: 'custom',
            children: bm.children.map(child => normalizeNativeBookmark(child, used)).filter(Boolean)
        };
        normalizeFolderChildTitles(folder.title, folder.children);
        return folder;
    }
    
    // 处理普通链接书签
    const url = normalizeUrlInput(bm.url || bm.target);
    if (!url) return null;
    const meta = generateHighResIconMeta(url);
    const iconType = bm.iconType === 'custom' ? 'custom' : 'favicon';
    const bookmark = {
        id: uniqueId(bm.id, 'bm', used),
        title: title || url,
        url,
        iconType,
        icon
    };

    if (bookmark.iconType === 'favicon') {
        bookmark.icon = bookmark.icon || meta.icon;
    } else {
        bookmark.icon = bookmark.icon || 'icons/default.svg';
    }
    return bookmark;
}

function mergeImportedData(current, incoming) {
    const base = current && Array.isArray(current.categories) ? deepClone(current) : { categories: [], activeCategory: null };
    const result = base;
    result.categories = Array.isArray(result.categories) ? result.categories : [];

    const idMap = new Map();
    const nameMap = new Map();
    const used = new Set();
    result.categories.forEach(cat => {
        used.add(cat.id);
        walkCategoryBookmarks(cat, bookmark => used.add(bookmark.id));
        if (cat.id) idMap.set(cat.id, cat);
        if (cat.name) nameMap.set(normalizeNameKey(cat.name), cat);
        cat.bookmarks = Array.isArray(cat.bookmarks) ? cat.bookmarks : [];
    });

    const incomingCategories = incoming && Array.isArray(incoming.categories) ? incoming.categories : [];
    incomingCategories.forEach(cat => {
        if (!cat) return;
        const nameKey = normalizeNameKey(cat.name);
        const target = (cat.id && idMap.get(cat.id)) || nameMap.get(nameKey);
        if (target) {
            mergeBookmarksIntoCategory(target, cat.bookmarks, used);
        } else {
            const newCat = {
                id: uniqueId(cat.id, 'cat', used),
                name: cat.name || '未命名分类',
                bookmarks: []
            };
            mergeBookmarksIntoCategory(newCat, cat.bookmarks, used);
            result.categories.push(newCat);
            if (newCat.id) idMap.set(newCat.id, newCat);
            if (newCat.name) nameMap.set(normalizeNameKey(newCat.name), newCat);
        }
    });

    const incomingActive = incoming?.activeCategory;
    const activeExists = result.categories.some(c => c.id === result.activeCategory);
    if (!activeExists) {
        const incomingExists = result.categories.some(c => c.id === incomingActive);
        result.activeCategory = incomingExists ? incomingActive : (result.categories[0]?.id || null);
    }

    const incomingBg = extractBackgroundFromData(incoming);
    const baseBg = extractBackgroundFromData(result) || extractBackgroundFromData(current);
    result.background = normalizeBackgroundSettings(incomingBg || baseBg || DEFAULT_SETTINGS.background);

    const mergedUiOpacity = normalizeUiOpacity(
        incoming?.uiOpacity ?? result.uiOpacity ?? current?.uiOpacity ?? DEFAULT_SETTINGS.uiOpacity
    );
    result.uiOpacity = mergedUiOpacity;

    return result;
}

function mergeBookmarksIntoCategory(targetCat, bookmarks, used) {
    if (!targetCat || !Array.isArray(bookmarks)) return;
    const existingUrls = new Set();
    walkCategoryBookmarks(targetCat, (bm) => {
        if (bm.type === 'folder') return;
        const u = normalizeUrlInput(bm.url || bm.target);
        if (u) existingUrls.add(u);
    });
    function mergeList(target, incoming) {
        for (const bookmark of incoming) {
            if (bookmark.type === 'folder') {
                const match = target.find(item => item.type === 'folder' && item.title === bookmark.title);
                const children = match?.children || [];
                mergeList(children, bookmark.children);
                if (!match && (children.length || !bookmark.children.length)) {
                    target.push({ ...bookmark, id: uniqueId(bookmark.id, 'folder', used), children });
                }
            } else {
                const url = normalizeUrlInput(bookmark.url || bookmark.target);
                if (!url || existingUrls.has(url)) continue;
                existingUrls.add(url);
                target.push({ ...bookmark, id: uniqueId(bookmark.id, 'bm', used), url });
            }
        }
    }
    mergeList(targetCat.bookmarks, bookmarks);
}

function normalizeNameKey(name = '') {
    return name.trim().toLowerCase();
}

function parseWeTabData(raw) {
    const icons = raw?.data?.['store-icon']?.icons || raw?.icons;
    if (!Array.isArray(icons)) return null;
    const categories = [];

    icons.forEach((section, index) => {
        if (!section) return;
        const catId = section.id || generateId('cat');
        const catName = section.name || section.iconClass || `WeTab 分类 ${index + 1}`;
        const bookmarks = [];
        const children = Array.isArray(section.children) ? section.children : [];

        children.forEach(child => collectWeTabSites(child, bookmarks));

        if (bookmarks.length) {
            categories.push({
                id: catId,
                name: catName,
                bookmarks
            });
        }
    });

    if (!categories.length) return null;
    return {
        activeCategory: categories[0].id,
        categories
    };
}

function collectWeTabSites(node, bookmarks, folderName = '') {
    if (!node) return;
    if (node.type === 'folder-icon' && Array.isArray(node.children)) {
        const nextFolder = node.name || folderName;
        const folderChildren = [];
        node.children.forEach(child => collectWeTabSites(child, folderChildren, nextFolder));
        if (folderChildren.length) {
            const folderBookmark = buildFolderBookmark(node, folderChildren, nextFolder);
            bookmarks.push(folderBookmark);
        }
        return;
    }
    if (node.type && node.type !== 'site') {
        return;
    }
    const url = normalizeUrlInput(node.target || node.url);
    if (!url) return;
    const baseTitle = textField(node.name, textField(node.title, url));
    const title = baseTitle;
    const iconMeta = deriveWeTabIcon(node, url);
    bookmarks.push({
        id: generateId('bm'),
        title,
        url,
        iconType: iconMeta.iconType,
        icon: iconMeta.icon
    });
}

function buildFolderBookmark(folderNode, children, folderName = '') {
    const title = textField(folderName, textField(folderNode.name, '文件夹'));
    const normalizedChildren = normalizeFolderChildTitles(title, children, { clone: true });
    let iconSrc = resolveWeTabImage(folderNode.bgImage);
    if (!iconSrc && folderNode.bgType === 'color' && folderNode.bgColor) {
        iconSrc = buildColorSwatchDataUrl(folderNode.bgColor, title.slice(0, 2));
    }
    if (!iconSrc && children.length) {
        iconSrc = children[0].icon || '';
    }
    if (!iconSrc) {
        const firstUrl = children[0]?.url;
        const meta = firstUrl ? generateHighResIconMeta(firstUrl) : null;
        iconSrc = meta?.icon || 'icons/default.svg';
    }
    return {
        id: folderNode.id || generateId('folder'),
        title,
        url: '#',
        type: 'folder',
        iconType: 'custom',
        icon: iconSrc,
        children: normalizedChildren
    };
}

function deriveWeTabIcon(entry, url) {
    const bgType = textField(entry.bgType).toLowerCase();
    if (bgType === 'image') {
        const imageSrc = resolveWeTabImage(entry.bgImage);
        if (imageSrc) {
            return {
                iconType: 'custom',
                icon: imageSrc
            };
        }
    }
    if (bgType === 'color' && entry.bgColor) {
        return {
            iconType: 'custom',
            icon: buildColorSwatchDataUrl(entry.bgColor, entry.bgText || entry.name)
        };
    }
    const meta = generateHighResIconMeta(url);
    return {
        iconType: 'favicon',
        icon: meta.icon
    };
}

function resolveWeTabImage(bgImage) {
    if (!bgImage) return '';
    if (typeof bgImage === 'string') return bgImage;
    if (typeof bgImage === 'object') {
        const preferredKeys = ['large', 'medium', 'small', 'url', 'src'];
        for (const key of preferredKeys) {
            if (bgImage[key]) {
                return bgImage[key];
            }
        }
    }
    return '';
}

function migrateSwatchIcon(src) {
    let svg;
    try {
        svg = decodeURIComponent(src.slice('data:image/svg+xml,'.length));
    } catch (error) {
        console.warn('旧版文字图标编码无效', error);
        return '';
    }
    const doc = new DOMParser().parseFromString(svg, 'application/xml');
    const rect = doc.querySelector('svg[viewBox="0 0 64 64"] > rect[width="64"][height="64"][rx="12"]');
    if (!rect) return '';
    return buildColorSwatchDataUrl(rect.getAttribute('fill'), doc.querySelector('text')?.textContent);
}

function buildColorSwatchDataUrl(color, label = '') {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 64;
    const context = canvas.getContext('2d');
    context.fillStyle = '#888';
    context.fillStyle = textField(color, '#888');
    context.roundRect(0, 0, 64, 64, 12);
    context.fill();
    context.fillStyle = 'rgba(255,255,255,0.92)';
    context.font = '700 18px Arial, sans-serif';
    context.textAlign = 'center';
    context.textBaseline = 'middle';
    context.fillText(Array.from(textField(label)).slice(0, 2).join(''), 32, 32);
    return canvas.toDataURL('image/png');
}

function dataUrlToBlob(dataUrl) {
    if (typeof dataUrl !== 'string' || !/^data:/i.test(dataUrl)) return null;
    const comma = dataUrl.indexOf(',');
    if (comma < 0) return null;
    const meta = dataUrl.slice(5, comma);
    const type = meta.split(';')[0] || 'application/octet-stream';
    const content = dataUrl.slice(comma + 1);
    try {
        const decoded = decodeURIComponent(content);
        const bytes = /;base64$/i.test(meta) ? Uint8Array.from(atob(decoded), char => char.charCodeAt(0)) : decoded;
        return new Blob([bytes], { type });
    } catch (_) {
        return null;
    }
}

function blobToDataUrl(blob) {
    if (!blob.type && blob.name) {
        const type = inferMimeFromExtension(blob.name.split('.').pop());
        if (type) blob = blob.slice(0, blob.size, type);
    }
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = reject;
        reader.readAsDataURL(blob);
    });
}

function inferMimeFromExtension(ext = '') {
    const map = {
        jpg: 'image/jpeg',
        jpeg: 'image/jpeg',
        png: 'image/png',
        ico: 'image/x-icon',
        webp: 'image/webp',
        avif: 'image/avif',
        gif: 'image/gif'
    };
    const lowered = ext.toLowerCase();
    return map[lowered] || '';
}

let backgroundRequest = 0;
async function applyBackgroundFromSettings() {
    const request = ++backgroundRequest;
    const normalizedBg = normalizeBackgroundSettings(appSettings.background);
    appSettings.background = normalizedBg;
    const rawImageUrl = normalizedBg.image || '';
    const imageUrl = resolveAssetDisplayUrl(rawImageUrl);
    const root = document.documentElement;

    if (!imageUrl) {
        if (root) {
            root.style.setProperty('--custom-bg-image', 'none');
            root.style.setProperty('--custom-bg-opacity', 0);
        }
        if (document.body) {
            document.body.classList.remove('custom-bg-enabled');
        }
        return;
    }

    if (root) {
        root.style.setProperty('--custom-bg-opacity', normalizedBg.opacity);
    }

    return new Promise((resolve) => {
        const img = new Image();
        let done = false;
        const finish = (ok) => {
            if (done) return;
            done = true;
            clearTimeout(timer);
            img.onload = img.onerror = null;
            if (request !== backgroundRequest) return resolve();
            if (ok) {
                if (root) root.style.setProperty('--custom-bg-image', cssImageUrl(imageUrl));
                if (document.body) document.body.classList.add('custom-bg-enabled');
            } else if (document.body) {
                root?.style.setProperty('--custom-bg-image', 'none');
                document.body.classList.remove('custom-bg-enabled');
            }
            resolve();
        };
        img.onload = () => finish(true);
        img.onerror = () => finish(false);
        const timer = setTimeout(() => finish(false), 1500);
        img.src = imageUrl;
    });
}

function extractBackgroundFromData(data) {
    if (!data || typeof data !== 'object') return null;
    const raw = data.background;
    if (raw && typeof raw === 'object') {
        return normalizeBackgroundSettings(raw);
    }
    return null;
}

function attachBackgroundToData(data) {
    if (!data || typeof data !== 'object') return data;
    // When data was NOT loaded from server (_dataFromServer is false), the
    // appSettings may contain defaults. In that case, if data already has
    // background info (e.g. from emergency backup), preserve it instead of
    // overwriting with potentially-reset defaults.
    if (!_dataFromServer && data.background && data.background.image) {
        // data already has real background info; don't overwrite with defaults
        return data;
    }
    const normalized = normalizeBackgroundSettings(appSettings.background);
    data.background = normalized;
    data.uiOpacity = getUiOpacity();
    return data;
}

function persistBackgroundChange() {
    return saveData();
}

function updateBackgroundControlsUI() {
    const uiOpacity = applyUiOpacity(appSettings.uiOpacity);
    if (els.uiOpacity) {
        els.uiOpacity.value = Math.round(uiOpacity * 100);
    }
    if (els.uiOpacityValue) {
        els.uiOpacityValue.textContent = `${Math.round(uiOpacity * 100)}%`;
    }

    const background = normalizeBackgroundSettings(appSettings.background);
    appSettings.background = background;

    if (els.backgroundOpacity) {
        els.backgroundOpacity.value = Math.round(background.opacity * 100);
    }
    if (els.backgroundOpacityValue) {
        els.backgroundOpacityValue.textContent = `${Math.round(background.opacity * 100)}%`;
    }
    if (els.bgSourceTip) {
        els.bgSourceTip.textContent = '本地：背景保存到本地数据库，可导出数据迁移。';
    }

    const actualImageUrl = background.image;
    const displayUrl = background.source;
    const isUrl = !!displayUrl;

    if (els.backgroundUrlInput) {
        els.backgroundUrlInput.disabled = false;
        els.backgroundUrlInput.placeholder = 'https://example.com/background.jpg';
        els.backgroundUrlInput.value = isUrl ? displayUrl : '';
    }

    const urlModeTip = document.getElementById('urlModeTip');
    if (urlModeTip) {
        urlModeTip.textContent = '推荐使用稳定的图片链接；链接图片会自动下载并保存到本地数据库。';
    }

    if (els.bgStatusTag) {
        if (!actualImageUrl) {
            els.bgStatusTag.textContent = '🖼️ 未设置背景';
            els.bgStatusTag.className = 'bg-tag';
        } else if (isPersistedAssetPath(actualImageUrl)) {
            els.bgStatusTag.textContent = '📦 本地数据库';
            els.bgStatusTag.className = 'bg-tag accent';
        } else if (actualImageUrl.startsWith('data:')) {
            els.bgStatusTag.textContent = '📦 本地数据';
            els.bgStatusTag.className = 'bg-tag';
        } else {
            els.bgStatusTag.textContent = '🔗 图片链接';
            els.bgStatusTag.className = 'bg-tag';
        }
    }

    if (els.bgModeTabs && els.bgModePanels) {
        const targetMode = isUrl ? 'url' : 'upload';
        Array.from(els.bgModeTabs).forEach(t => {
            t.classList.toggle('active', t.dataset.mode === targetMode);
            t.disabled = false;
        });
        Array.from(els.bgModePanels).forEach(p => p.classList.toggle('hidden', p.dataset.mode !== targetMode));
    }

    if (els.backgroundPreview) {
        const hasImage = !!actualImageUrl;
        const previewUrl = resolveAssetDisplayUrl(actualImageUrl);
        els.backgroundPreview.classList.toggle('has-image', hasImage);
        els.backgroundPreview.style.backgroundImage = hasImage ? cssImageUrl(previewUrl) : 'none';
        els.backgroundPreview.style.setProperty('--bg-preview-opacity', background.opacity);
    }
    if (els.clearBackgroundBtn) {
        els.clearBackgroundBtn.disabled = !actualImageUrl;
    }
}

function handleUiOpacityInput(event, { persist = false } = {}) {
    const slider = event?.target || els.uiOpacity;
    if (!slider) return;
    const raw = parseInt(slider.value, 10);
    const opacity = normalizeUiOpacity(raw / 100);
    applyUiOpacity(opacity);
    if (appData && typeof appData === 'object') {
        appData.uiOpacity = opacity;
    }
    if (els.uiOpacityValue) {
        els.uiOpacityValue.textContent = `${Math.round(opacity * 100)}%`;
    }
    if (persist) {
        saveData();
    }
}

function handleBackgroundOpacityInput(event) {
    const slider = event?.target || els.backgroundOpacity;
    if (!slider) return;
    const raw = parseInt(slider.value, 10);
    const opacity = clamp01(raw / 100, appSettings.background?.opacity);
    appSettings.background = normalizeBackgroundSettings({
        ...appSettings.background,
        opacity
    });
    saveSettings();
    applyBackgroundFromSettings({ allowBlocking: true });
    updateBackgroundControlsUI();
}

async function handleBackgroundImageChange(event) {
    const generation = sessionGeneration;
    const file = event.target?.files?.[0];
    if (!file) return;
    try {
        const persistedUrl = await persistBlobAsset(file, {
            fileName: file.name || 'background',
            sourceUrl: `background:${file.name || ''}`
        });
        if (generation !== sessionGeneration) return;
        if (!persistedUrl) return alert('请选择 PNG、JPEG、WebP、GIF、ICO 或 AVIF 图片。');
        await saveBackgroundImage(persistedUrl, '');
    } catch (error) {
        if (generation === sessionGeneration) alert(`保存背景失败，${error.message}`);
    } finally {
        event.target.value = '';
    }
}

async function saveBackgroundImage(image, source) {
    if (importing) return;
    const generation = sessionGeneration;
    appSettings.background = normalizeBackgroundSettings({ ...appSettings.background, image, source });
    await saveData({ immediate: true });
    if (generation !== sessionGeneration) return;
    applyBackgroundFromSettings();
    updateBackgroundControlsUI();
}

async function handleBackgroundUrlChange() {
    const generation = sessionGeneration;
    if (!els.backgroundUrlInput) return;
    const url = els.backgroundUrlInput.value.trim();
    
    if (!url) {
        clearBackgroundImage();
        return;
    }
    
    if (!httpUrl(url)) {
        alert('请输入有效的图片链接地址');
        return;
    }

    try {
        const persistedUrl = await fetchExternalAssetToLocal(url, { maxBytes: DEFAULT_EXTERNAL_FETCH_MAX_BYTES });
        if (generation !== sessionGeneration) return;
        if (!persistedUrl) {
            throw new Error('无法下载该图片');
        }
        await saveBackgroundImage(persistedUrl, url);
    } catch (error) {
        console.error('拉取背景图片失败:', error);
        alert(`拉取背景图片失败：${error.message}`);
    }
}

function clearBackgroundImage() {
    appSettings.background = normalizeBackgroundSettings({
        ...appSettings.background,
        image: '',
        source: ''
    });
    if (els.backgroundImageInput) {
        els.backgroundImageInput.value = '';
    }
    if (els.backgroundUrlInput) {
        els.backgroundUrlInput.value = '';
    }
    applyBackgroundFromSettings({ allowBlocking: true });
    updateBackgroundControlsUI();
    persistBackgroundChange();
}

function bindBackgroundControls() {
    if (els.toggleBgSettingsBtn && els.bgSettingsPanel) {
        els.toggleBgSettingsBtn.addEventListener('click', () => {
            const isHidden = els.bgSettingsPanel.classList.contains('hidden');
            els.bgSettingsPanel.classList.toggle('hidden', !isHidden);
            els.toggleBgSettingsBtn.textContent = isHidden ? '收起设置' : '设置背景';
        });
    }
    if (els.backgroundImageInput) {
        els.backgroundImageInput.addEventListener('change', handleBackgroundImageChange);
    }
    if (els.uiOpacity) {
        els.uiOpacity.addEventListener('input', handleUiOpacityInput);
        els.uiOpacity.addEventListener('change', (e) => handleUiOpacityInput(e, { persist: true }));
    }
    if (els.backgroundOpacity) {
        els.backgroundOpacity.addEventListener('input', handleBackgroundOpacityInput);
        els.backgroundOpacity.addEventListener('change', (e) => {
            handleBackgroundOpacityInput(e);
            persistBackgroundChange();
        });
    }
    if (els.clearBackgroundBtn) {
        els.clearBackgroundBtn.addEventListener('click', () => {
            clearBackgroundImage();
        });
    }
    
    // 背景录入模式切换（上传/链接）
    if (els.bgModeTabs && els.bgModePanels) {
        Array.from(els.bgModeTabs).forEach(tab => {
            tab.addEventListener('click', () => {
                const mode = tab.dataset.mode;
                Array.from(els.bgModeTabs).forEach(t => t.classList.toggle('active', t.dataset.mode === mode));
                Array.from(els.bgModePanels).forEach(p => p.classList.toggle('hidden', p.dataset.mode !== mode));
            });
        });
    }
    
    // URL 输入框变化
    if (els.backgroundUrlInput) {
        els.backgroundUrlInput.addEventListener('blur', handleBackgroundUrlChange);
        els.backgroundUrlInput.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') {
                handleBackgroundUrlChange();
            }
        });
    }
}

function updateStorageInfoVisibility(mode) {
    toggleSettingsSection(els.browserStorageInfo, true);
}

function toggleSettingsSection(el, show) {
    if (!el) return;
    el.classList.toggle('hidden', !show);
}

function populateSettingsForm() {
    // 填充自定义域名
    if (els.customDomainInput) {
        els.customDomainInput.value = appSettings.customDomain || '';
    }
    updateBackgroundControlsUI();
}

function syncSettingsFromUI() {
    appSettings = mergeSettingsWithDefaults({
        ...appSettings,
        uiOpacity: els.uiOpacity ? parseInt(els.uiOpacity.value, 10) / 100 : appSettings.uiOpacity,
        background: normalizeBackgroundSettings({
            ...appSettings.background,
            opacity: els.backgroundOpacity ? parseInt(els.backgroundOpacity.value, 10) / 100 : appSettings.background?.opacity,
            image: appSettings.background?.image
        })
    });
    appSettings.storageMode = STORAGE_MODES.BROWSER;
    appSettings.background = normalizeBackgroundSettings(appSettings.background);
    if (appData && typeof appData === 'object') {
        appData.uiOpacity = appSettings.uiOpacity;
    }
    applyBackgroundFromSettings({ allowBlocking: true });
    updateBackgroundControlsUI();
}

function bindSettingsInputListeners() {
    // 纯本地模式无需额外配置输入项
}

async function applyStorageConfig() {
    if (importing) return;
    const generation = sessionGeneration;
    const input = els.customDomainInput?.value.trim() ?? getApiBaseUrl();
    const origin = api.normalizeOrigin(input);
    if (input && !origin) return alert('请输入有效的服务地址，HTTPS 页面仅允许 HTTPS 地址');
    const changed = origin !== getApiBaseUrl();
    try {
        if (changed && origin && origin !== location.origin &&
            !confirm(`将切换到 ${origin} 进行登录并读写书签。确认信任该服务吗？`)) return;
        if (changed && (origin || !chrome.runtime?.id)) {
            const response = await _safeFetch(`${origin || location.origin}/api/setup/status`, { cache: 'no-store' });
            const status = response?.ok && await response.json();
            if (!status?.ok || typeof status.needsSetup !== 'boolean') throw new Error('无法连接目标 WebNav 服务');
        }
        if (generation !== sessionGeneration || importing) return;
        syncSettingsFromUI();
        await saveData({ immediate: true });
        if (generation !== sessionGeneration) return;
        if (changed) {
            api.rememberOrigin(origin);
            location.reload();
            return;
        }
        updateStorageInfoVisibility(STORAGE_MODES.BROWSER);
        closeSettingsModal();
    } catch (error) {
        if (generation === sessionGeneration) alert(`无法保存设置，${error.message}`);
    }
}

function isPointerOutsideOpenModals(target) {
    // 检查是否点击在右键菜单上
    const contextMenus = document.querySelectorAll('.context-menu');
    for (const menu of contextMenus) {
        if (menu.contains(target)) return false;
    }
    
    // 检查是否点击在批量操作状态栏上
    const batchStatusBar = document.getElementById('batchStatusBar');
    if (batchStatusBar && batchStatusBar.contains(target)) return false;
    
    const modals = [els.bookmarkModal, els.categoryModal, els.settingsModal, els.folderModal].filter(m => m && !m.classList.contains('hidden'));
    if (!modals.length) return false;
    return modals.every(modal => {
        const content = modal.querySelector('.modal-content');
        return content ? !content.contains(target) : true;
    });
}

// --- 事件监听 ---

let _eventListenersBound = false;

function setupEventListeners() {
    if (_eventListenersBound) return;
    _eventListenersBound = true;

    bindSettingsInputListeners();
    bindBackgroundControls();
    bindBookmarkSearchEvents();

    if (els.sidebarToggleBtn) {
        els.sidebarToggleBtn.addEventListener('click', () => {
            toggleMobileSidebar();
        });
    }

    if (els.sidebarBackdrop) {
        els.sidebarBackdrop.addEventListener('click', () => {
            closeMobileSidebar({ focusToggle: true });
        });
    }

    window.addEventListener('resize', scheduleResponsiveLayoutSync, { passive: true });
    window.addEventListener('orientationchange', scheduleResponsiveLayoutSync);
    if (window.visualViewport) {
        window.visualViewport.addEventListener('resize', scheduleResponsiveLayoutSync, { passive: true });
        window.visualViewport.addEventListener('scroll', scheduleResponsiveLayoutSync, { passive: true });
    }
    
    // 书签网格空白区域右键菜单
    if (els.bookmarkGrid) {
        els.bookmarkGrid.addEventListener('contextmenu', (e) => {
            // 只在点击空白区域时触发（不是书签卡片或添加按钮）
            const target = e.target;
            const isCard = target.closest('.bookmark-card');
            const isAddCard = target.closest('.add-bookmark-card');
            if (!isCard && !isAddCard) {
                e.preventDefault();
                const currentCat = getActiveCategory();
                showGridContextMenu(e.clientX, e.clientY, {
                    categoryId: currentCat?.id || appData.activeCategory,
                    folderId: null
                });
            }
        });
    }
    
    // 文件夹模态框内空白区域右键菜单
    if (els.folderContent) {
        els.folderContent.addEventListener('contextmenu', (e) => {
            // 只在点击空白区域时触发（不是书签卡片或添加按钮）
            const target = e.target;
            const isCard = target.closest('.bookmark-card');
            const isAddCard = target.closest('.add-bookmark-card');
            if (!isCard && !isAddCard && openFolderId) {
                e.preventDefault();
                showGridContextMenu(e.clientX, e.clientY, {
                    categoryId: openFolderCategoryId || appData.activeCategory,
                    folderId: openFolderId
                });
            }
        });
    }
    
    // 搜索
    if (els.searchEngineSelect) {
        els.searchEngineSelect.addEventListener('change', () => {
            appSettings.searchEngine = els.searchEngineSelect.value;
            saveSettings();
            updateSearchPlaceholder(appSettings.searchEngine);
        });
    }

    if (els.searchForm) {
        els.searchForm.addEventListener('submit', (e) => {
            e.preventDefault();
            const query = els.searchInput.value.trim();
            if (query) {
                const engine = appSettings.searchEngine || 'google';
                let url = '';
                switch (engine) {
                    case 'bing':
                        url = `https://www.bing.com/search?q=${encodeURIComponent(query)}`;
                        break;
                    case 'baidu':
                        url = `https://www.baidu.com/s?wd=${encodeURIComponent(query)}`;
                        break;
                    case 'yahoo':
                        url = `https://search.yahoo.com/search?p=${encodeURIComponent(query)}`;
                        break;
                    case 'google':
                    default:
                        url = `https://www.google.com/search?q=${encodeURIComponent(query)}`;
                        break;
                }
                window.location.href = url;
            }
        });
    }

    // 模态框关闭
    els.cancelBookmarkBtn.onclick = () => {
        const keepFolderOpen = !!(openFolderId && !(els.folderModal && els.folderModal.classList.contains('hidden')));
        closeModals({ keepFolderOpen });
    };
    els.cancelCategoryBtn.onclick = closeModals;
    if (els.closeSettingsBtn) {
        els.closeSettingsBtn.onclick = applyStorageConfig;
    }
    if (els.settingsBtn) {
        els.settingsBtn.onclick = () => {
            closeMobileSidebar();
            openSettingsModal();
        };
    }
    if (els.retryUncachedIconsBtn) {
        els.retryUncachedIconsBtn.addEventListener('click', retryUncachedIcons);
    }
    if (els.closeFolderBtn) {
        els.closeFolderBtn.onclick = () => {
            if (openFolderId) {
                const loc = findBookmarkLocation(openFolderId);
                if (loc && loc.parentFolderId) {
                    const parentCard = findBookmarkCardElement(loc.parentFolderId);
                    if (document.startViewTransition) {
                        document.startViewTransition(() => {
                            openFolderModal(loc.parentFolderId, { anchorElement: parentCard });
                        });
                    } else {
                        openFolderModal(loc.parentFolderId, { anchorElement: parentCard });
                    }
                    return;
                }
            }
            closeFolderModal();
        };
    }
    if (els.applySettingsBtn) {
        els.applySettingsBtn.onclick = () => {
            applyStorageConfig();
        };
    }
    window.addEventListener('pointerdown', (e) => {
        // 检查是否点击在右键菜单上
        pointerDownOnContextMenu = !!e.target.closest('.context-menu');
        pointerDownOutsideModal = isPointerOutsideOpenModals(e.target);
    });
    window.addEventListener('pointerup', (e) => {
        // 如果是在右键菜单上点击的，不触发关闭模态框
        if (pointerDownOnContextMenu) {
            pointerDownOutsideModal = false;
            pointerDownOnContextMenu = false;
            return;
        }
        const pointerUpOutside = isPointerOutsideOpenModals(e.target);
        if (pointerDownOutsideModal && pointerUpOutside) {
            closeModals();
        }
        pointerDownOutsideModal = false;
        pointerDownOnContextMenu = false;
    });

    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            if (isMobileLayout() && isMobileSidebarOpen) {
                closeMobileSidebar({ focusToggle: true });
                return;
            }
            // 如果在批量选择模式，先退出批量选择
            if (batchSelectState.enabled) {
                toggleBatchSelectMode(false);
                return;
            }
            const keepFolderOpen = !!(openFolderId && !(els.folderModal && els.folderModal.classList.contains('hidden')));
            closeModals({ keepFolderOpen });
        }
    });

    if (els.folderModalTitle) {
        els.folderModalTitle.style.cursor = 'pointer';
        els.folderModalTitle.title = '点击重命名';
        els.folderModalTitle.onclick = () => {
            enableFolderTitleEditing();
        };
    }

    // 添加分类
    els.addCategoryBtn.onclick = () => {
        closeMobileSidebar();
        els.categoryForm.reset();
        animateModalVisibility(els.categoryModal, { open: true });
    };

    els.categoryForm.onsubmit = (e) => {
        e.preventDefault();
        if (importing) return;
        const name = els.categoryName.value.trim();
        if (name) {
            appData.categories.push({
                id: generateId('cat'),
                name: name,
                bookmarks: []
            });
            // 分类创建是重要操作，立即保存
            saveData({ immediate: true });
            renderCategories(); // 重新渲染分类列表
            closeModals();
        }
    };

    // 添加类型切换
    Array.from(els.bookmarkTypeButtons || []).forEach(btn => {
        btn.addEventListener('click', () => {
            if (modalState.lockType && btn.dataset.type !== modalState.type) return;
            setModalType(btn.dataset.type || 'link', { lock: modalState.lockType });
        });
    });

    // 图标类型切换
    Array.from(els.iconTypeRadios).forEach(radio => {
        radio.addEventListener('change', (e) => {
            toggleIconInput(e.target.value);
        });
    });

    Array.from(els.storageModeRadios || []).forEach(radio => {
        radio.addEventListener('change', async (e) => {
            if (e.target.checked) {
                await handleStorageModeChange(e.target.value);
            }
        });
    });

    // 自定义图标预览
    els.customIconInput.addEventListener('change', async (event) => {
        const file = event.target.files[0];
        if (!file) return;
        if (file.type && !isBitmapMime(file.type)) {
            event.target.value = '';
            return alert('请选择 PNG、JPEG、WebP、GIF、ICO、BMP、AVIF 或 SVG 图片。');
        }
        selectedCustomIconSrc = '';
        const preview = await blobToDataUrl(file).catch(() => '');
        if (els.customIconInput.files[0] !== file || customIconMode !== 'upload') return;
        selectedCustomIconSrc = preview;
        setIconPreviewSource(preview);
    });
    bindCustomSwatchEvents();
    bindFolderExitDropzone();
    setupDragNavigation();

    els.bookmarkUrl.addEventListener('input', () => {
        if (normalizeUrlInput(els.bookmarkUrl.value) === lastAutoIconUrl) return;
        resetAutoIconSelection();
        if (document.querySelector('input[name="iconType"]:checked')?.value === 'favicon') {
            setIconPreviewSource('');
        }
    });

    // 自动填充标题 (简单的优化)
    els.bookmarkUrl.addEventListener('blur', () => {
        if (modalState.type === 'folder') return;
        if (!els.bookmarkTitle.value && els.bookmarkUrl.value) {
            try {
                const url = new URL(normalizeUrlInput(els.bookmarkUrl.value));
                els.bookmarkTitle.value = url.hostname;
            } catch (e) {
                // ignore invalid url
            }
        }
        // 仅新建书签时自动获取图标，编辑已有书签时不自动获取
        if (!modalState.editingId) {
            const activeIconType = document.querySelector('input[name="iconType"]:checked');
            if (activeIconType && activeIconType.value === 'favicon' && els.bookmarkUrl.value.trim()) {
                loadAutoIconsForUrl(els.bookmarkUrl.value.trim(), {
                    desiredSrc: pendingAutoIconSelectionSrc
                });
            }
        }
    });

    if (els.bookmarkCategory) {
        els.bookmarkCategory.addEventListener('change', () => {
            modalState.targetCategoryId = els.bookmarkCategory.value;
            modalState.targetFolderId = null;
        });
    }

    // 保存书签/文件夹
    els.bookmarkForm.onsubmit = async (e) => {
        e.preventDefault();

        // 防止重复提交
        if (isFormSubmitting || importing) return;

        const title = (els.bookmarkTitle.value || '').trim();
        if (!title) {
            alert('请输入名称');
            return;
        }
        const categoryId = els.bookmarkCategory.value;
        const targetFolderId = modalState.targetFolderId;
        if (!getBookmarkList(categoryId, targetFolderId)) {
            alert('原目标已失效，请重新选择分类');
            return;
        }
        if (modalState.editingId) {
            const existing = findBookmarkLocation(modalState.editingId);
            if (!existing || existing.categoryId !== modalState.originCategoryId ||
                existing.parentFolderId !== modalState.originFolderId ||
                (existing.bookmark.type === 'folder') !== (modalState.type === 'folder')) {
                alert('原书签已被移动或删除，请重新打开编辑');
                return;
            }
            const fields = bookmarkEditFields(existing.bookmark);
            if (fields.some((value, index) => value !== modalState.originalFields[index])) {
                alert('书签已在其他页面修改，请重新打开编辑');
                return;
            }
        }
        modalState.targetCategoryId = categoryId;
        const keepFolderOpen = !!(openFolderId && !(els.folderModal && els.folderModal.classList.contains('hidden')));

        if (modalState.type === 'folder') {
            persistFolderFromForm(title, categoryId, targetFolderId, { keepFolderOpen });
            return;
        }

        const normalizedUrl = normalizeUrlInput(els.bookmarkUrl.value.trim());
        if (!normalizedUrl) {
            alert('请输入有效网址');
            return;
        }

        // 锁定提交，显示 loading
        isFormSubmitting = true;
        const generation = sessionGeneration;
        const editingData = appData;
        const submitBtn = els.bookmarkForm.querySelector('button[type="submit"], .btn-primary');
        const formSubmitBtn = document.querySelector('#bookmarkModal .modal-footer .btn-primary');
        const saveBtnEl = formSubmitBtn || submitBtn;
        if (saveBtnEl) {
            saveBtnEl.disabled = true;
            saveBtnEl.dataset.origText = saveBtnEl.textContent;
            saveBtnEl.textContent = '保存中…';
            saveBtnEl.classList.add('is-saving');
        }

        try {
            const iconTypeEl = document.querySelector('input[name="iconType"]:checked');
            const iconType = iconTypeEl ? iconTypeEl.value : 'favicon';
            
            let iconUrl = '';

            if (iconType === 'custom') {
                const file = customIconMode === 'upload' && els.customIconInput.files[0];
                if (file && !file.type) {
                    try {
                        iconUrl = await persistBlobAsset(file, { fileName: file.name });
                    } catch (error) {
                        if (generation === sessionGeneration) alert(`保存图标失败，${error.message}`);
                        return;
                    }
                } else if (selectedCustomIconSrc) {
                    iconUrl = selectedCustomIconSrc;
                } else if (file) {
                    iconUrl = await blobToDataUrl(file);
                } else if (customIconMode === 'swatch') {
                    iconUrl = buildColorSwatchDataUrl(
                        (els.swatchColor && els.swatchColor.value) || DEFAULT_SWATCH_COLOR,
                        deriveSwatchText()
                    );
                    selectedCustomIconSrc = iconUrl;
                } else {
                    return alert('请上传图片或选择纯色文字图标');
                }
            } else {
                if (selectedAutoIcon?.forUrl === normalizedUrl) {
                    iconUrl = selectedAutoIcon.src;
                } else {
                    const iconMeta = generateHighResIconMeta(normalizedUrl);
                    iconUrl = iconMeta.icon;
                }
            }

            // 对已持久化的本地资产做路径规范化
            if (importing || editingData !== appData || normalizedUrl !== normalizeUrlInput(els.bookmarkUrl.value)) return;
            const resolvedIconUrl = safeIconUrl(iconUrl);
            if (!resolvedIconUrl) return alert('图标地址无效');

            const bookmarkData = {
                id: modalState.editingId || generateId('bm'),
                title,
                url: normalizedUrl,
                icon: resolvedIconUrl,
                iconType
            };

            const targetList = getBookmarkList(categoryId, targetFolderId);
            if (!targetList) {
                alert('未找到目标分类，保存失败');
                return;
            }
            let insertIndex = targetList.length;

            if (modalState.editingId) {
                const existingLoc = findBookmarkLocation(modalState.editingId);
                if (existingLoc) {
                    const sameContainer = existingLoc.categoryId === categoryId && (existingLoc.parentFolderId || null) === targetFolderId;
                    if (sameContainer) {
                        insertIndex = Math.min(existingLoc.index, targetList.length);
                    }
                    removeBookmarkAtLocation(existingLoc);
                }
            }

            insertBookmarkToList(targetList, insertIndex, bookmarkData);
            // 书签创建/编辑是重要操作，立即保存
            saveData({ immediate: true });

            // ---- 同步等待图标缓存入库 ----
            const bmId = bookmarkData.id;
            if (iconType === 'favicon') {
                await _syncCacheIcon(bmId, iconUrl);
            } else if (iconType === 'custom' && iconUrl && iconUrl.startsWith('data:')) {
                await _syncPersistCustomIcon(bmId, iconUrl, title);
            }

            if (generation !== sessionGeneration) return;
            renderApp();
            refreshOpenFolderView();
            closeModals({ keepFolderOpen });
        } finally {
            // 解锁
            isFormSubmitting = false;
            if (saveBtnEl) {
                saveBtnEl.disabled = false;
                saveBtnEl.textContent = saveBtnEl.dataset.origText || '保存';
                saveBtnEl.classList.remove('is-saving');
            }
        }
    };

    if (els.exportDataBtn) {
        els.exportDataBtn.addEventListener('click', exportDataAsFile);
    }

    // 备份恢复按钮
    const loadBackupsBtn = document.getElementById('loadBackupsBtn');
    if (loadBackupsBtn) {
        loadBackupsBtn.addEventListener('click', loadBackupList);
    }

    if (els.importDataInput) {
        els.importDataInput.addEventListener('change', (e) => {
            if (e.target.files && e.target.files.length > 0) {
                const selectedSource = (els.importSourceSelect && els.importSourceSelect.value) || IMPORT_SOURCES.EDGE_TAB;
                const selectedMode = (els.importModeSelect && els.importModeSelect.value) || IMPORT_MODES.MERGE;
                handleImportDataFile(e.target.files[0], selectedSource, selectedMode);
            }
            e.target.value = '';
        });
    }
    if (els.refreshIconsBtn) {
        els.refreshIconsBtn.addEventListener('click', () => {
            if (els.bookmarkUrl.value.trim()) {
                loadAutoIconsForUrl(els.bookmarkUrl.value.trim(), {
                    desiredSrc: pendingAutoIconSelectionSrc,
                    force: true
                });
            } else {
                ensureAutoIconContainersVisible();
                setAutoIconStatus('请输入网址以获取图标。');
            }
        });
    }
    window.addEventListener('beforeunload', () => flushSaveData(true));
    window.addEventListener('pagehide', () => flushSaveData(true));
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'hidden') {
            flushSaveData(true);
        } else if (document.visibilityState === 'visible') {
            if (unsavedSnapshot && !activeSave && !pendingSave) saveData({ immediate: true, retry: true });
            else checkAndSyncLatestData();
        }
    });
}

function enableFolderTitleEditing() {
    if (!openFolderId || !els.folderModalTitle) return;
    const loc = findBookmarkLocation(openFolderId);
    if (!loc) return;

    const currentTitle = loc.bookmark.title;
    const input = document.createElement('input');
    input.type = 'text';
    input.value = currentTitle;
    input.className = 'folder-title-input';
    
    // Replace title with input
    els.folderModalTitle.style.display = 'none';
    els.folderModalTitle.parentNode.insertBefore(input, els.folderModalTitle);
    
    input.focus();
    input.select();

    const save = () => {
        const newTitle = input.value.trim();
        if (!importing && newTitle && newTitle !== currentTitle) {
            loc.bookmark.title = newTitle;
            // 文件夹重命名是用户主动操作，立即保存
            saveData({ immediate: true });
            renderApp(); // Update main grid to show new title
            // Update modal title text
            els.folderModalTitle.textContent = newTitle;
        }
        cleanup();
    };

    const cleanup = () => {
        if (input.parentNode) {
            input.parentNode.removeChild(input);
        }
        els.folderModalTitle.style.display = '';
    };

    input.addEventListener('blur', save);
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            save();
        } else if (e.key === 'Escape') {
            cleanup();
        }
    });
}

let navTimer = null;
function scheduleNavigation(action) {
    if (navTimer) return; // 如果已有计时器，不再重复调度，保持当前的计时
    navTimer = setTimeout(() => {
        action();
        navTimer = null; // 执行完毕后重置，允许下一次触发（实现连续导航）
    }, 600);
}
function cancelNavigation() {
    if (navTimer) {
        clearTimeout(navTimer);
        navTimer = null;
    }
}

function setupDragNavigation() {
    // 1. 拖拽到返回/关闭”按钮进行导航
    if (els.closeFolderBtn) {
        els.closeFolderBtn.addEventListener('dragover', (e) => {
            if (!dragState.draggingId) return;
            e.preventDefault();
            e.stopPropagation();
            scheduleNavigation(() => {
                if (openFolderId) {
                    const loc = findBookmarkLocation(openFolderId);
                    if (loc && loc.parentFolderId) {
                        const parentAnchor = findBookmarkCardElement(loc.parentFolderId);
                        openFolderModal(loc.parentFolderId, { anchorElement: parentAnchor });
                    } else {
                        closeFolderModal();
                        // 文件夹关闭后，立即将占位符移动到主网格，防止松手时位置判定失效
                        if (els.bookmarkGrid) {
                            positionPlaceholderAtEnd(els.bookmarkGrid);
                        }
                    }
                }
            });
        });
        els.closeFolderBtn.addEventListener('dragleave', (e) => {
            cancelNavigation();
        });
        els.closeFolderBtn.addEventListener('drop', (e) => {
             e.preventDefault();
             cancelNavigation();
             if (openFolderId) {
                const loc = findBookmarkLocation(openFolderId);
                if (loc && loc.parentFolderId) {
                    const parentAnchor = findBookmarkCardElement(loc.parentFolderId);
                    openFolderModal(loc.parentFolderId, { anchorElement: parentAnchor });
                } else {
                    closeFolderModal();
                    if (els.bookmarkGrid) {
                        positionPlaceholderAtEnd(els.bookmarkGrid);
                    }
                }
            }
        });
    }

    // 2. 拖拽到文件夹外部区域（遮罩层）关闭文件夹
    if (els.folderModal) {
        els.folderModal.addEventListener('dragover', (e) => {
            if (!dragState.draggingId) return;
            e.preventDefault();
            if (e.target === els.folderModal) {
                scheduleNavigation(() => {
                    closeFolderModal();
                    // 文件夹关闭后，立即将占位符移动到主网格
                    if (els.bookmarkGrid) {
                        positionPlaceholderAtEnd(els.bookmarkGrid);
                    }
                });
            } else {
                if (e.target.closest('.modal-content')) {
                    cancelNavigation();
                }
            }
        });
        els.folderModal.addEventListener('dragleave', (e) => {
            if (e.target === els.folderModal) {
                cancelNavigation();
            }
        });
    }
}
