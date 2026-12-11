// 组件的全部数据字段

const SERVER_CONFIG = window.SERVER_CONFIG;

export function createState() {
    return {
        // 数据
        tweets: [],
        currentPage: 1,
        totalPages: 1,
        totalCount: 0,
        perPage: 10,
        hasPrev: false,
        hasNext: false,
        loading: true,
        allowDelete: SERVER_CONFIG.allowDelete,
        isAdmin: SERVER_CONFIG.isAdmin,
        username: SERVER_CONFIG.username,
        loginEnabled: SERVER_CONFIG.loginEnabled,
        currentLang: SERVER_CONFIG.currentLang,

        // 后台任务事件流
        jobEventSource: null,
        jobStatuses: {},

        // 作者列表
        authorsDialogOpen: false,
        authorsLoading: false,
        authors: [],
        authorsPage: 1,
        authorsTotalPages: 1,
        authorsTotal: 0,
        authorsKeyword: '',
        authorsSort: 'tweets',

        // 标签
        tags: [],
        isTagFilterMode: false,
        tagFilterId: null,
        tagsDialogOpen: false,
        tagEditorOpen: false,
        tagEditorTweet: null,
        newTagName: '',

        // 导出 zip
        exportDialogOpen: false,
        exportLoading: false,
        exportSummary: null,
        exportSummaryToken: 0,
        exportIncludeMedia: true,
        exportError: '',

        // 仪表盘
        dashboardDialogOpen: false,
        dashboardLoading: false,
        dashboard: null,

        // 待聚焦的推文 ID（纯前端状态，不写入 URL）
        pendingFocusTweetId: null,
        lastFocusedTweetId: null,
        focusToken: 0,
        focusAutoAdjustCleanup: null,
        // 下一次写入地址栏的 focus（仅用于“定位”场景；普通翻页不携带）
        nextUrlFocusTweetId: null,

        // 翻译字典（在组件内使用）
        translations: SERVER_CONFIG.translations,
        // PhotoSwipe 实例集合
        photoswipeInstances: {},
        singleVideoLightbox: null,
        timelineVideoModules: null,
        videoPlaceholderDataUrl: 'data:image/svg+xml;charset=UTF-8,%3Csvg xmlns%3D%22http%3A//www.w3.org/2000/svg%22 viewBox%3D%220 0 1280 720%22%3E%3Crect width%3D%221280%22 height%3D%22720%22 fill%3D%22%231f2937%22/%3E%3Ccircle cx%3D%22640%22 cy%3D%22360%22 r%3D%2288%22 fill%3D%22%23000000%22 fill-opacity%3D%220.55%22/%3E%3Cpolygon points%3D%22615%2C312 615%2C408 700%2C360%22 fill%3D%22%23ffffff%22/%3E%3C/svg%3E',

        // 推文完整日期显示状态
        fullDateDisplay: {},

        // 删除对话框
        deleteDialogOpen: false,
        tweetToDelete: null,
        deleteMediaFiles: false,  // 是否同时删除媒体文件

        // 重置设置确认对话框
        resetConfirmDialogOpen: false,

        // 详细信息对话框
        detailDialogOpen: false,
        detailTweet: null,

        // Raw 数据对话框
        rawDialogOpen: false,
        rawTweet: null,
        rawText: '',

        // 清除引用对话框
        clearQuoteDialogOpen: false,
        tweetToClearQuote: null,

        // 页码跳转
        jumpToPage: null,

        // 穿越模式
        travelerMode: false,
        travelerPage: 1,
        travelerStartX: 0,
        travelerInCancelZone: false,

        // 搜索功能
        searchDialogOpen: false,
        searchKeyword: '',
        searchInName: true,
        searchInScreenName: true,
        searchInText: true,
        filterUndownloadedMedia: false,
        isSearchMode: false,
        isFilterMode: false,
        isAuthorFilterMode: false,
        authorFilterKey: '',
        authorFilterValue: '',
        currentSearchKeyword: '',
        // 进入搜索/筛选前的页码（用于清除后恢复）
        preSearchTimelinePage: null,
        preSearchGalleryPage: null,

        // 设置对话框
        settingsDialogOpen: false,

        // 媒体完整性检查
        integrityDialogOpen: false,
        integrityState: 'idle',
        integrityMode: '',
        integrityTotal: 0,
        integrityChecked: 0,
        integrityFailed: 0,
        integrityItems: [],
        integritySelectedPaths: [],
        integritySelectionTouched: false,
        integrityError: '',
        integrityDeleting: false,
        integrityTracking: false,  // 是否跟随事件流更新状态

        // “筛选此作者推文”默认使用的字段（写入 cookie）
        authorFilterField: 'user_id',

        // 媒体缓存策略（写入 cookie；后端 /media 会读取）
        // maxage: 较长 max-age；immutable: 较长 max-age + immutable；no_store: 不缓存
        mediaCachePolicy: 'maxage',

        // 内容重载后是否自动滚动到顶部（写入 cookie）
        autoScrollTopAfterReload: false,

        // loading 期间主内容区高度锁，降低骨架屏与真实内容切换时的跳变感
        mainContentMinHeight: 0,
        mainContentHeightUnlockTimer: null,
        preserveScrollAfterReload: false,
        reloadStartScrollY: 0,

        // 头像来源：'local' 或 'twitter' 或 'mixed'
        avatarSource: 'mixed',

        // 重载服务器状态
        isRefreshingCache: false,
        // 重启服务器状态
        isRestarting: false,
        // 重启主程序（twegui 进程）
        isRestartingMainApp: false,

        // 下载媒体相关
        downloadDialogOpen: false,
        downloadState: 'idle',  // idle, loading, starting, downloading, completed, error, stopped
        downloadPhotoCount: 0,
        downloadVideoCount: 0,
        downloadFirstPhotoTweetId: '',
        downloadFirstVideoTweetId: '',
        downloadBatchNumber: '1',
        downloadType: 'all',  // all, photo, video
        downloadPbs404RetryEnabled: true,
        downloadTotal: 0,
        downloadCompleted: 0,
        downloadFailed: 0,
        downloadFailedItems: [],
        downloadError: '',
        downloadTracking: false,  // 是否跟随事件流更新状态
        downloadExistingDirs: [],  // 现有目录列表
        downloadBasePath: '',  // 基础路径

        // 备份同步相关
        backupDialogOpen: false,
        backupState: 'idle',  // idle, checking, syncing, completed, error, cancelled
        backupResults: [],  // 检查结果列表
        backupNeedsSyncCount: 0,
        backupTotal: 0,
        backupCompleted: 0,
        backupOverallPercentage: 0,
        backupCurrentTotalFiles: 0,
        backupCurrentCompletedFiles: 0,
        backupCurrentPercentage: 0,
        backupMessage: '',
        backupCurrentDest: '',
        backupCurrentFile: '',
        backupError: '',
        backupTracking: false,  // 是否跟随事件流更新状态

        // 画廊模式相关
        viewMode: 'timeline',  // 'timeline' | 'gallery'
        galleryMediaType: 'all',  // 'all' | 'photo' | 'video'
        galleryMedia: [],  // 当前页的媒体列表
        galleryPage: 1,
        galleryTotalPages: 1,
        galleryTotalCount: 0,
        galleryPerPage: 50,  // 画廊模式每页显示数量
        galleryColumns: 4,  // 画廊列数（可调整）
        galleryHasPrev: false,
        galleryHasNext: false,

        // 画廊页码跳转（与 galleryPage 同步，输入框显示当前页便于修改）
        galleryJumpToPage: 1,
    };
}
