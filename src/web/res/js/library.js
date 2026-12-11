// 收藏整理：作者列表、标签、仪表盘

export default {
    // ===== 作者 =====

    async openAuthorsDialog() {
        this.authorsDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        await this.loadAuthors(1);
    },

    closeAuthorsDialog() {
        this.authorsDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
    },

    async loadAuthors(page) {
        this.authorsLoading = true;
        try {
            const params = new URLSearchParams({ page, per_page: 48, sort: this.authorsSort });
            if (this.authorsKeyword.trim()) {
                params.set('q', this.authorsKeyword.trim());
            }
            const response = await fetch(`/api/authors?${params}`);
            const data = await response.json();
            this.authors = data.authors || [];
            this.authorsPage = data.page;
            this.authorsTotalPages = data.total_pages;
            this.authorsTotal = data.total;
        } catch (error) {
            console.error('加载作者列表失败:', error);
        } finally {
            this.authorsLoading = false;
        }
    },

    // 点击作者：用现有的作者筛选查看 TA 的内容，时间线或画廊沿用当前模式
    openAuthor(author) {
        this.closeAuthorsDialog();
        this.filterByAuthor(author);
    },

    // ===== 标签 =====

    async loadTags() {
        try {
            const response = await fetch('/api/tags');
            const data = await response.json();
            this.tags = data.tags || [];
        } catch (error) {
            console.error('加载标签失败:', error);
        }
    },

    tagFilterName() {
        const tag = this.tags.find(item => item.id === this.tagFilterId);
        return tag ? tag.name : String(this.tagFilterId);
    },

    // 进入标签筛选（与搜索、作者筛选互斥）
    filterByTag(tag) {
        if (!this.isSearchMode && !this.isFilterMode && !this.isAuthorFilterMode && !this.isTagFilterMode) {
            this.preSearchTimelinePage = this.currentPage;
            this.preSearchGalleryPage = this.galleryPage;
        }
        this.isTagFilterMode = true;
        this.tagFilterId = tag.id;
        this.isAuthorFilterMode = false;
        this.authorFilterKey = '';
        this.authorFilterValue = '';
        this.isSearchMode = false;
        this.isFilterMode = false;
        this.currentSearchKeyword = '';
        this.searchKeyword = '';
        this.filterUndownloadedMedia = false;
        this.closeTagsDialog();
        if (this.viewMode === 'gallery') {
            this.loadGalleryMedia(1);
        } else {
            this.loadTweets(1);
        }
    },

    clearTagFilter() {
        this.isTagFilterMode = false;
        this.tagFilterId = null;
    },

    async openTagsDialog() {
        this.tagsDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        await this.loadTags();
    },

    closeTagsDialog() {
        this.tagsDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
    },

    async renameTag(tag) {
        const name = prompt(this.getTranslation('web_tag_rename_prompt'), tag.name);
        if (name === null || !name.trim() || name.trim() === tag.name) return;
        const response = await fetch(`/api/tags/${tag.id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name.trim() })
        });
        if (!response.ok) {
            alert(this.getTranslation('web_tag_name_conflict'));
            return;
        }
        await this.loadTags();
        this.refreshTagsOnPage();
    },

    async deleteTag(tag) {
        const message = this.getTranslation('web_tag_delete_confirm')
            .replace('{name}', tag.name)
            .replace('{count}', tag.tweet_count);
        if (!confirm(message)) return;
        await fetch(`/api/tags/${tag.id}`, { method: 'DELETE' });
        await this.loadTags();
        if (this.tagFilterId === tag.id) {
            this.clearSearch();
        } else {
            this.refreshTagsOnPage();
        }
    },

    // 重命名或删除标签后，当前页推文卡片上的标签也要更新
    refreshTagsOnPage() {
        if (this.viewMode === 'timeline') {
            this.loadTweets(this.currentPage, false);
        }
    },

    async openTagEditor(tweet) {
        this.tagEditorTweet = tweet;
        this.newTagName = '';
        this.tagEditorOpen = true;
        document.documentElement.classList.add('modal-open');
        await this.loadTags();
    },

    closeTagEditor() {
        this.tagEditorOpen = false;
        this.tagEditorTweet = null;
        document.documentElement.classList.remove('modal-open');
    },

    tweetHasTag(tag) {
        const tags = (this.tagEditorTweet && this.tagEditorTweet.tags) || [];
        return tags.some(item => item.id === tag.id);
    },

    async toggleTweetTag(tag) {
        const tweet = this.tagEditorTweet;
        if (!tweet) return;
        const url = this.tweetHasTag(tag)
            ? `/api/tweet/${encodeURIComponent(tweet.id)}/tags/${tag.id}`
            : `/api/tweet/${encodeURIComponent(tweet.id)}/tags`;
        const options = this.tweetHasTag(tag)
            ? { method: 'DELETE' }
            : {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ tag_id: tag.id })
            };
        await this.applyTweetTagChange(tweet, url, options);
    },

    async addNewTag() {
        const name = this.newTagName.trim();
        const tweet = this.tagEditorTweet;
        if (!name || !tweet) return;
        await this.applyTweetTagChange(tweet, `/api/tweet/${encodeURIComponent(tweet.id)}/tags`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name })
        });
        this.newTagName = '';
    },

    async applyTweetTagChange(tweet, url, options) {
        try {
            const response = await fetch(url, options);
            const data = await response.json();
            if (!response.ok) {
                alert(data.error || 'Error');
                return;
            }
            tweet.tags = data.tags;
            await this.loadTags();
        } catch (error) {
            alert(error.message);
        }
    },

    // ===== 仪表盘 =====

    async openDashboard() {
        this.dashboardDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        this.dashboardLoading = true;
        try {
            const response = await fetch('/api/dashboard');
            this.dashboard = await response.json();
        } catch (error) {
            console.error('加载仪表盘失败:', error);
        } finally {
            this.dashboardLoading = false;
        }
    },

    closeDashboard() {
        this.dashboardDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
    },

    formatBytes(bytes) {
        const units = ['B', 'KB', 'MB', 'GB', 'TB'];
        let value = Number(bytes) || 0;
        let unit = 0;
        while (value >= 1024 && unit < units.length - 1) {
            value /= 1024;
            unit += 1;
        }
        return `${unit === 0 ? value : value.toFixed(1)} ${units[unit]}`;
    },

    formatDateTime(milliseconds) {
        if (!milliseconds) return this.getTranslation('web_dashboard_never');
        return new Date(milliseconds).toLocaleString(this.currentLang);
    },

    // 仪表盘里的后台任务：只列出运行过的
    activeJobs() {
        const names = {
            download: 'web_download_media',
            thumbnail: 'web_job_thumbnail',
            integrity: 'web_integrity_title',
            backup: 'web_backup_sync',
        };
        return Object.keys(names)
            .filter(kind => this.jobStatuses[kind] && this.jobStatuses[kind].state !== 'idle')
            .map(kind => {
                const status = this.jobStatuses[kind];
                const done = status.completed ?? status.checked ?? 0;
                return {
                    kind,
                    name: this.getTranslation(names[kind]),
                    state: status.state,
                    progress: status.total ? `${done}/${status.total}` : '',
                };
            });
    },
};
