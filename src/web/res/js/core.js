// 基础：翻译、列表状态与地址栏同步、页面初始化
import { getCookie, setCookie } from './utils.js';

export default {

    // 安全获取翻译，如果找不到就返回key
    getTranslation(key) {
        return this.translations[key] || key;
    },

    // 格式化总推文数
    formatTotalTweets() {
        return this.getTranslation('web_total_tweets').replace('{count}', this.totalCount);
    },

    // 将当前“搜索/筛选/作者筛选 + 页码 + focus(可选)”同步到地址栏
    buildListUrl(page, focusTweetId = null) {
        const url = new URL(window.location.href);
        const sp = url.searchParams;

        // 先清理本页面相关参数，避免残留
        const keysToClear = [
            'page',
            'focus',
            'q',
            'in_name',
            'in_screen_name',
            'in_text',
            'has_undownloaded_media',
            'author_key',
            'author_value',
            'tag'
        ];
        keysToClear.forEach(k => sp.delete(k));

        // page
        const pageNum = parseInt(page);
        if (!isNaN(pageNum) && pageNum >= 2) {
            sp.set('page', String(pageNum));
        }

        // focus（仅用于时间线定位；如果传入则写入 URL）
        if (focusTweetId !== null && focusTweetId !== undefined) {
            const fid = String(focusTweetId).trim();
            if (fid) {
                sp.set('focus', fid);
            }
        }

        // 标签和作者筛选（与搜索/筛选互斥）
        if (this.isTagFilterMode && this.tagFilterId) {
            sp.set('tag', String(this.tagFilterId));
        } else if (this.isAuthorFilterMode && this.authorFilterKey && this.authorFilterValue) {
            sp.set('author_key', String(this.authorFilterKey));
            sp.set('author_value', String(this.authorFilterValue));
        } else {
            // 搜索
            if (this.isSearchMode && this.currentSearchKeyword) {
                sp.set('q', String(this.currentSearchKeyword));
                if (this.searchInName) sp.set('in_name', '1');
                if (this.searchInScreenName) sp.set('in_screen_name', '1');
                if (this.searchInText) sp.set('in_text', '1');
            }
            // 筛选
            if (this.isFilterMode) {
                sp.set('has_undownloaded_media', '1');
            }
        }

        const newSearch = sp.toString();
        const newUrl = newSearch ? `${url.pathname}?${newSearch}` : url.pathname;
        return newUrl;
    },

    // 从 URL 读取“搜索/筛选/作者筛选”状态，并同步到 UI 状态
    applyListStateFromUrl(urlParams) {
        const tagId = parseInt(urlParams.get('tag'));
        this.isTagFilterMode = !isNaN(tagId);
        this.tagFilterId = isNaN(tagId) ? null : tagId;
        if (this.isTagFilterMode) {
            this.isAuthorFilterMode = false;
            this.authorFilterKey = '';
            this.authorFilterValue = '';
            this.isSearchMode = false;
            this.isFilterMode = false;
            this.currentSearchKeyword = '';
            this.searchKeyword = '';
            this.filterUndownloadedMedia = false;
            return;
        }

        const authorKey = (urlParams.get('author_key') || '').trim();
        const authorValue = (urlParams.get('author_value') || '').trim();
        if (authorKey && authorValue) {
            // 作者筛选优先（与搜索/筛选互斥）
            this.isAuthorFilterMode = true;
            this.authorFilterKey = authorKey;
            this.authorFilterValue = authorValue;

            this.isSearchMode = false;
            this.isFilterMode = false;
            this.currentSearchKeyword = '';
            this.searchKeyword = '';
            this.filterUndownloadedMedia = false;
            return;
        }

        // 非作者筛选：先清作者筛选
        this.isAuthorFilterMode = false;
        this.authorFilterKey = '';
        this.authorFilterValue = '';

        // 筛选（可单独存在，也可与搜索共存）
        const hasFilter = urlParams.get('has_undownloaded_media') === '1';
        this.isFilterMode = hasFilter;
        this.filterUndownloadedMedia = hasFilter;

        // 搜索
        const q = (urlParams.get('q') || '').trim();
        if (q) {
            this.isSearchMode = true;
            this.currentSearchKeyword = q;
            this.searchKeyword = q;

            // 兼容：如果 URL 只给了 q（没有任何 in_*），默认按“全选范围”处理
            const hasAnyScopeParam = urlParams.has('in_name') || urlParams.has('in_screen_name') || urlParams.has('in_text');
            if (!hasAnyScopeParam) {
                this.searchInName = true;
                this.searchInScreenName = true;
                this.searchInText = true;
            } else {
                this.searchInName = (urlParams.get('in_name') === '1');
                this.searchInScreenName = (urlParams.get('in_screen_name') === '1');
                this.searchInText = (urlParams.get('in_text') === '1');
            }
        } else {
            this.isSearchMode = false;
            this.currentSearchKeyword = '';
            this.searchKeyword = '';
            // 注意：不主动改 searchIn*，避免用户回退后下次搜索需要重新勾选
        }
    },

    // 初始化
    init() {
        // 保存实例到全局变量，供 PhotoSwipe 按钮回调使用
        window.tweetAppInstance = this;

        // 从 cookie 读取已保存的设置
        const savedAvatarSource = getCookie('twegui_avatarSource');
        if (savedAvatarSource && ['local', 'twitter', 'mixed'].includes(savedAvatarSource)) {
            this.avatarSource = savedAvatarSource;
        }

        const savedPerPage = getCookie('twegui_perPage');
        if (savedPerPage) {
            const perPageNum = parseInt(savedPerPage);
            if (!isNaN(perPageNum) && perPageNum >= 1 && perPageNum <= 200) {
                this.perPage = perPageNum;
            }
        }

        // 读取画廊模式设置
        const savedViewMode = getCookie('twegui_viewMode');
        if (savedViewMode && ['timeline', 'gallery'].includes(savedViewMode)) {
            this.viewMode = savedViewMode;
        }

        // 读取上次浏览的页码（分别记忆时间线/画廊）
        const savedTimelinePage = getCookie('twegui_lastTimelinePage');
        if (savedTimelinePage) {
            const pageNum = parseInt(savedTimelinePage);
            if (!isNaN(pageNum) && pageNum >= 1) {
                this.currentPage = pageNum;
            }
        }

        const savedGalleryPage = getCookie('twegui_lastGalleryPage');
        if (savedGalleryPage) {
            const pageNum = parseInt(savedGalleryPage);
            if (!isNaN(pageNum) && pageNum >= 1) {
                this.galleryPage = pageNum;
            }
        }
        this.galleryJumpToPage = this.galleryPage;

        const savedGalleryColumns = getCookie('twegui_galleryColumns');
        if (savedGalleryColumns) {
            const cols = parseInt(savedGalleryColumns);
            if (!isNaN(cols) && cols >= 3 && cols <= 7) {
                this.galleryColumns = cols;
            }
        }

        const savedGalleryPerPage = getCookie('twegui_galleryPerPage2');
        if (savedGalleryPerPage) {
            const gpp = parseInt(savedGalleryPerPage);
            if (!isNaN(gpp) && gpp >= 50 && gpp <= 1000) {
                this.galleryPerPage = gpp;
            }
        }

        // 读取“作者筛选字段”设置
        const savedAuthorFilterField = getCookie('twegui_authorFilterField');
        if (savedAuthorFilterField && ['screen_name', 'name', 'user_id'].includes(savedAuthorFilterField)) {
            this.authorFilterField = savedAuthorFilterField;
        }

        // 读取“媒体缓存策略”设置
        const savedMediaCachePolicy = getCookie('twegui_mediaCachePolicy');
        if (savedMediaCachePolicy && ['maxage', 'immutable', 'no_store'].includes(savedMediaCachePolicy)) {
            this.mediaCachePolicy = savedMediaCachePolicy;
        } else {
            // 没有 cookie 或值非法：写入默认值，确保后端能读到
            setCookie('twegui_mediaCachePolicy', this.mediaCachePolicy);
        }

        // 读取“内容重载后自动回到顶部”设置
        const savedAutoScrollTopAfterReload = getCookie('twegui_autoScrollTopAfterReload');
        if (savedAutoScrollTopAfterReload !== null) {
            this.autoScrollTopAfterReload = savedAutoScrollTopAfterReload === '1';
        } else {
            setCookie('twegui_autoScrollTopAfterReload', '0');
        }

        // 监听设置变化并保存到 cookie
        this.$watch('avatarSource', (value) => {
            setCookie('twegui_avatarSource', value);
        });

        this.$watch('perPage', (value) => {
            setCookie('twegui_perPage', value);
        });

        this.$watch('viewMode', (value) => {
            setCookie('twegui_viewMode', value);
        });

        this.$watch('currentPage', (value) => {
            const pageNum = parseInt(value);
            if (!isNaN(pageNum) && pageNum >= 1) {
                setCookie('twegui_lastTimelinePage', pageNum);
            }
        });

        this.$watch('galleryPage', (value) => {
            const pageNum = parseInt(value);
            if (!isNaN(pageNum) && pageNum >= 1) {
                setCookie('twegui_lastGalleryPage', pageNum);
                this.galleryJumpToPage = pageNum;
            }
        });

        this.$watch('galleryColumns', (value) => {
            setCookie('twegui_galleryColumns', value);
        });

        this.$watch('galleryPerPage', (value) => {
            setCookie('twegui_galleryPerPage', value);
        });

        this.$watch('authorFilterField', (value) => {
            if (value && ['screen_name', 'name', 'user_id'].includes(value)) {
                setCookie('twegui_authorFilterField', value);
            }
        });

        this.$watch('mediaCachePolicy', (value) => {
            if (value && ['maxage', 'immutable', 'no_store'].includes(value)) {
                setCookie('twegui_mediaCachePolicy', value);
            }
        });

        this.$watch('autoScrollTopAfterReload', (value) => {
            setCookie('twegui_autoScrollTopAfterReload', value ? '1' : '0');
        });

        // 计算初始页码：URL 的 page 优先；否则使用上次保存的页码
        const urlParams = new URLSearchParams(window.location.search);
        const focusFromUrl = (urlParams.get('focus') || '').trim();
        if (focusFromUrl) {
            // focus 参数表示想定位到时间线某条推文
            this.viewMode = 'timeline';
            this.pendingFocusTweetId = focusFromUrl;
        }

        // 初始化时根据 URL 同步搜索/筛选/作者筛选状态
        this.applyListStateFromUrl(urlParams);

        const urlPageRaw = urlParams.get('page');
        let initialPage = 1;
        let pageFromUrl = false;
        if (urlPageRaw !== null) {
            const urlPage = parseInt(urlPageRaw);
            if (!isNaN(urlPage) && urlPage >= 1) {
                initialPage = urlPage;
                pageFromUrl = true;
            }
        } else {
            // 如果 URL 指定了搜索/筛选/作者筛选，但没指定 page，则默认从第 1 页开始
            if (this.isSearchMode || this.isFilterMode || this.isAuthorFilterMode || this.isTagFilterMode) {
                initialPage = 1;
                pageFromUrl = true;
            }
        }
        if (!pageFromUrl) {
            initialPage = this.viewMode === 'gallery' ? (this.galleryPage || 1) : (this.currentPage || 1);
        }

        // 同步地址栏与历史状态（用 replaceState，避免新增一条历史记录）
        const newUrl = this.buildListUrl(initialPage, focusFromUrl || null);
        history.replaceState({ page: initialPage, mode: this.viewMode, focus: focusFromUrl || null }, '', newUrl);

        this.loadTags();
        this.initJobEvents();

        // 根据当前模式加载数据
        if (this.viewMode === 'gallery') {
            this.loadGalleryMedia(initialPage, false);
        } else {
            this.loadTweets(initialPage, false);
        }

        // 监听浏览器前进后退事件
        window.addEventListener('popstate', (event) => {
            const urlParams = new URLSearchParams(window.location.search);
            // 回退/前进时按 URL 还原搜索/筛选/作者筛选状态
            this.applyListStateFromUrl(urlParams);
            const page = parseInt(urlParams.get('page')) || 1;
            const focusFromUrl = (urlParams.get('focus') || '').trim();

            // 优先按 history.state 恢复模式（仅前端状态，不写入 URL）
            const modeFromState = event && event.state ? event.state.mode : null;
            if (modeFromState && ['timeline', 'gallery'].includes(modeFromState)) {
                this.viewMode = modeFromState;
            }

            // 仅时间线模式响应 focus
            if (this.viewMode === 'timeline' && focusFromUrl) {
                this.pendingFocusTweetId = focusFromUrl;
            } else {
                this.pendingFocusTweetId = null;
            }

            if (this.viewMode === 'gallery') {
                if (page !== this.galleryPage) {
                    this.loadGalleryMedia(page, false);
                } else {
                    // 仅模式变化但页码未变：也要重新初始化 PhotoSwipe，否则点击会直接跳转 href
                    this.$nextTick(() => {
                        this.initGalleryPhotoSwipe();
                    });
                }
            } else {
                if (page !== this.currentPage) {
                    this.loadTweets(page, false);
                } else {
                    // 同理：页码未变时也确保已绑定 PhotoSwipe
                    this.$nextTick(() => {
                        this.initPhotoSwipe();
                        this.applyPendingFocusTweet();
                    });
                }
            }
        });
    },
};
