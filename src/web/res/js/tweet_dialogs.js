// 单条推文的对话框：删除、详情、原始数据、清除引用

export default {

    // 显示删除对话框
    showDeleteDialog(tweet) {
        this.tweetToDelete = tweet;
        this.deleteDialogOpen = true;
        document.documentElement.classList.add('modal-open');
    },

    // 关闭删除对话框
    closeDeleteDialog() {
        this.deleteDialogOpen = false;
        this.tweetToDelete = null;
        this.deleteMediaFiles = false;  // 重置勾选状态
        document.documentElement.classList.remove('modal-open');
    },

    // 显示详细信息对话框
    showDetailDialog(tweet) {
        this.detailTweet = tweet;
        this.detailDialogOpen = true;
        document.documentElement.classList.add('modal-open');
    },

    // 关闭详细信息对话框
    closeDetailDialog() {
        this.detailDialogOpen = false;
        this.detailTweet = null;
        document.documentElement.classList.remove('modal-open');
    },

    // 显示 Raw 数据对话框
    showRawDialog(tweet) {
        this.rawTweet = tweet;
        this.rawText = this.getTranslation('web_loading') || '...';
        this.rawDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        // 原始 JSON 体积大，不随列表下发，打开时再按需拉取
        const tweetId = tweet && tweet.id;
        if (!tweetId) {
            this.rawText = '';
            return;
        }
        fetch(`/api/tweet/${encodeURIComponent(tweetId)}/raw`)
            .then(resp => resp.ok ? resp.text() : Promise.reject(new Error(`HTTP ${resp.status}`)))
            .then(text => {
                if (this.rawTweet === tweet) this.rawText = text;
            })
            .catch(error => {
                if (this.rawTweet === tweet) this.rawText = String(error);
            });
    },

    // 关闭 Raw 数据对话框
    closeRawDialog() {
        this.rawDialogOpen = false;
        this.rawTweet = null;
        this.rawText = '';
        document.documentElement.classList.remove('modal-open');
    },

    // 显示清除引用对话框
    showClearQuoteDialog(tweet) {
        this.tweetToClearQuote = tweet;
        this.clearQuoteDialogOpen = true;
        document.documentElement.classList.add('modal-open');
    },

    // 关闭清除引用对话框
    closeClearQuoteDialog() {
        this.clearQuoteDialogOpen = false;
        this.tweetToClearQuote = null;
        document.documentElement.classList.remove('modal-open');
    },

    // 清除引用推文数据
    async clearQuote() {
        if (!this.tweetToClearQuote) return;

        try {
            const response = await fetch(`/api/tweet/${this.tweetToClearQuote.id}/clear_quote`, {
                method: 'POST'
            });

            const data = await response.json();

            if (response.ok && data.success) {
                // 成功，重新加载当前页
                this.closeClearQuoteDialog();
                await this.loadTweets(this.currentPage);
            } else {
                const errorMsg = data.error || this.getTranslation('web_unknown_error');
                alert(this.getTranslation('web_clear_quote_failed').replace('{error}', errorMsg));
            }
        } catch (error) {
            console.error('清除引用数据失败:', error);
            alert(this.getTranslation('web_clear_quote_failed').replace('{error}', error.message));
        }
    },

    // 删除推文
    async deleteTweet(type) {
        if (!this.tweetToDelete) return;

        try {
            let url = `/api/tweet/${this.tweetToDelete.id}?type=${type}`;
            if (this.deleteMediaFiles) {
                url += '&delete_media=1';
            }
            const response = await fetch(url, {
                method: 'DELETE'
            });

            const data = await response.json();

            if (response.ok && data.success) {
                // 删除成功，重新加载当前页
                this.closeDeleteDialog();
                await this.loadTweets(this.currentPage);
            } else {
                const errorMsg = data.error || this.getTranslation('web_unknown_error');
                alert(this.getTranslation('web_delete_failed').replace('{error}', errorMsg));
            }
        } catch (error) {
            console.error('删除推文失败:', error);
            alert(this.getTranslation('web_delete_failed').replace('{error}', error.message));
        }
    },
};
