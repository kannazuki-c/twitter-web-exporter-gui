// 把当前筛选结果导出为 zip

export default {

    // 与 loadTweets / loadGalleryMedia 相同的筛选参数
    exportQuery() {
        const params = new URLSearchParams();
        params.set('mode', this.viewMode === 'gallery' ? 'gallery' : 'timeline');
        if (this.viewMode === 'gallery') params.set('type', this.galleryMediaType);
        if (this.isSearchMode && this.currentSearchKeyword) {
            params.set('q', this.currentSearchKeyword);
            if (this.searchInName) params.set('in_name', '1');
            if (this.searchInScreenName) params.set('in_screen_name', '1');
            if (this.searchInText) params.set('in_text', '1');
        }
        if (this.isFilterMode) params.set('has_undownloaded_media', '1');
        if (this.isAuthorFilterMode && this.authorFilterKey && this.authorFilterValue) {
            params.set('author_key', this.authorFilterKey);
            params.set('author_value', this.authorFilterValue);
        }
        if (this.isTagFilterMode && this.tagFilterId) params.set('tag', this.tagFilterId);
        params.set('include_media', this.exportIncludeMedia ? '1' : '0');
        return params;
    },

    exportHasFilter() {
        return this.isSearchMode || this.isFilterMode || this.isAuthorFilterMode || this.isTagFilterMode
            || (this.viewMode === 'gallery' && this.galleryMediaType !== 'all');
    },

    async openExportDialog() {
        this.exportDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        await this.loadExportSummary();
    },

    closeExportDialog() {
        this.exportDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
    },

    async loadExportSummary() {
        const token = ++this.exportSummaryToken;
        this.exportLoading = true;
        this.exportError = '';
        this.exportSummary = null;
        try {
            const response = await fetch('/api/export/summary?' + this.exportQuery().toString());
            if (!response.ok) throw new Error(response.status);
            const summary = await response.json();
            if (token === this.exportSummaryToken) this.exportSummary = summary;
        } catch (error) {
            console.error('准备导出失败:', error);
            if (token === this.exportSummaryToken) this.exportError = this.getTranslation('web_export_failed');
        } finally {
            if (token === this.exportSummaryToken) this.exportLoading = false;
        }
    },

    // 交给浏览器下载：zip 由服务器边打包边发送，页面不用等它完成
    startExport() {
        const link = document.createElement('a');
        link.href = '/api/export/zip?' + this.exportQuery().toString();
        link.download = '';
        document.body.appendChild(link);
        link.click();
        link.remove();
        this.closeExportDialog();
    },
};
