// 搜索、筛选、作者筛选

export default {

    // 打开搜索对话框
    openSearchDialog() {
        this.searchDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        // 如果已有搜索，填入之前的关键词
        if (this.isSearchMode) {
            this.searchKeyword = this.currentSearchKeyword;
        }
        // 如果已有筛选，恢复筛选状态
        if (this.isFilterMode) {
            this.filterUndownloadedMedia = true;
        }
    },

    // 关闭搜索对话框
    closeSearchDialog() {
        this.searchDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
    },

    // 执行搜索/筛选
    doSearch() {
        const keyword = this.searchKeyword.trim();
        // 只有在有关键词且至少勾选了一个搜索范围时，才算有效的关键词搜索
        const hasKeywordSearch = keyword && (this.searchInName || this.searchInScreenName || this.searchInText);
        const hasFilter = this.filterUndownloadedMedia;

        // 必须有搜索关键词或筛选条件
        if (!hasKeywordSearch && !hasFilter) return;

        // 首次进入搜索/筛选时，记录进入前页码（清除时恢复）
        if (!this.isSearchMode && !this.isFilterMode && !this.isAuthorFilterMode && !this.isTagFilterMode) {
            this.preSearchTimelinePage = this.currentPage;
            this.preSearchGalleryPage = this.galleryPage;
        }

        // 搜索/筛选会覆盖作者和标签筛选模式
        this.clearTagFilter();
        this.isAuthorFilterMode = false;
        this.authorFilterKey = '';
        this.authorFilterValue = '';

        // 设置搜索模式（只有有效的关键词搜索才算搜索模式）
        this.isSearchMode = hasKeywordSearch;
        this.currentSearchKeyword = hasKeywordSearch ? keyword : '';
        this.isFilterMode = hasFilter;
        this.closeSearchDialog();
        if (this.viewMode === 'gallery') {
            this.loadGalleryMedia(1);
        } else {
            this.loadTweets(1);
        }
    },

    // 筛选此作者的推文
    resolveAuthorFilter(tweet) {
        const key = (this.authorFilterField && ['screen_name', 'name', 'user_id'].includes(this.authorFilterField))
            ? this.authorFilterField
            : 'screen_name';
        const raw = tweet ? tweet[key] : '';
        const value = raw === null || raw === undefined ? '' : String(raw);
        if (value) return { key, value };
        // 老数据可能没有 user_id，退回 screen_name
        return tweet && tweet.screen_name ? { key: 'screen_name', value: String(tweet.screen_name) } : null;
    },

    // 在新标签页打开“作者筛选”结果
    openAuthorFilterInNewTab(tweet) {
        const authorFilter = this.resolveAuthorFilter(tweet);
        if (!authorFilter) return;

        const url = new URL(window.location.href);
        const sp = url.searchParams;

        // 清理搜索/筛选相关参数，保留其他无关参数
        [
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
        ].forEach((k) => sp.delete(k));

        sp.set('author_key', authorFilter.key);
        sp.set('author_value', authorFilter.value);
        url.search = sp.toString();
        window.open(url.toString(), '_blank', 'noopener');
    },

    // 筛选此作者的推文（当前页内切换）
    filterByAuthor(tweet) {
        const authorFilter = this.resolveAuthorFilter(tweet);
        if (!authorFilter) return;
        const key = authorFilter.key;
        const value = authorFilter.value;

        // 首次进入作者筛选时，记录进入前页码（清除时恢复）
        if (!this.isSearchMode && !this.isFilterMode && !this.isAuthorFilterMode && !this.isTagFilterMode) {
            this.preSearchTimelinePage = this.currentPage;
            this.preSearchGalleryPage = this.galleryPage;
        }

        // 作者筛选模式：清空搜索/筛选
        this.clearTagFilter();
        this.isAuthorFilterMode = true;
        this.authorFilterKey = key;
        this.authorFilterValue = value;
        this.isSearchMode = false;
        this.isFilterMode = false;
        this.currentSearchKeyword = '';
        this.searchKeyword = '';
        this.filterUndownloadedMedia = false;
        this.closeSearchDialog();

        if (this.viewMode === 'gallery') {
            this.loadGalleryMedia(1);
        } else {
            this.loadTweets(1);
        }
    },

    // 从画廊 PhotoSwipe 中打开作者筛选结果（新标签页）
    filterByAuthorFromGallery(media) {
        this.openAuthorFilterInNewTab(media);
    },

    // 清除搜索
    clearSearch() {
        const targetTimelinePage = this.preSearchTimelinePage || 1;
        const targetGalleryPage = this.preSearchGalleryPage || 1;
        this.clearTagFilter();
        this.isSearchMode = false;
        this.isFilterMode = false;
        this.isAuthorFilterMode = false;
        this.authorFilterKey = '';
        this.authorFilterValue = '';
        this.currentSearchKeyword = '';
        this.searchKeyword = '';
        this.filterUndownloadedMedia = false;
        this.preSearchTimelinePage = null;
        this.preSearchGalleryPage = null;
        this.closeSearchDialog();
        if (this.viewMode === 'gallery') {
            this.loadGalleryMedia(targetGalleryPage);
        } else {
            this.loadTweets(targetTimelinePage);
        }
    },
};
