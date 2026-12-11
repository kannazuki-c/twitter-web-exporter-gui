// 设置对话框与服务器操作
import { deleteCookie } from './utils.js';

export default {

    // 设置对话框
    openSettingsDialog() {
        this.settingsDialogOpen = true;
        document.documentElement.classList.add('modal-open');
    },

    closeSettingsDialog() {
        this.settingsDialogOpen = false;
        if (!this.integrityDialogOpen) {
            document.documentElement.classList.remove('modal-open');
        }
    },

    openResetConfirmDialog() {
        this.resetConfirmDialogOpen = true;
        document.documentElement.classList.add('modal-open');
    },
    closeResetConfirmDialog() {
        this.resetConfirmDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
    },

    // 作者筛选显示文案
    getAuthorFilterDisplay() {
        const key = this.authorFilterKey;
        const value = this.authorFilterValue;
        if (!this.isAuthorFilterMode || !key || !value) return '';
        if (key === 'screen_name') return '@' + value;
        if (key === 'name') return value;
        if (key === 'user_id') return value;
        return value;
    },

    // 重置所有设置
    resetSettings() {
        // 删除所有保存的 cookie
        deleteCookie('twegui_avatarSource');
        deleteCookie('twegui_perPage');
        deleteCookie('twegui_viewMode');
        deleteCookie('twegui_lastTimelinePage');
        deleteCookie('twegui_lastGalleryPage');
        deleteCookie('twegui_authorFilterField');
        deleteCookie('twegui_autoScrollTopAfterReload');

        // 恢复默认值
        this.avatarSource = 'mixed';
        this.perPage = 10;
        this.authorFilterField = 'user_id';
        this.autoScrollTopAfterReload = false;

        // 重新加载第一页
        this.loadTweets(1);
    },

    // 定位到推文（在非搜索模式下找到该推文所在的页面）
    async locateTweet(tweet) {
        if (!tweet || !tweet.id) return;

        try {
            const response = await fetch(`/api/tweet/${tweet.id}/locate?per_page=${this.perPage}`);
            const data = await response.json();

            if (response.ok && data.success) {
                // 清除搜索/筛选模式
                this.isSearchMode = false;
                this.isFilterMode = false;
                this.currentSearchKeyword = '';
                this.searchKeyword = '';
                this.filterUndownloadedMedia = false;
                this.preSearchTimelinePage = null;
                this.preSearchGalleryPage = null;

                // 跳转到推文所在的页面
                this.pendingFocusTweetId = tweet.id;
                this.nextUrlFocusTweetId = tweet.id;
                await this.loadTweets(data.page);
            } else {
                const errorMsg = data.error || this.getTranslation('web_unknown_error');
                alert(this.getTranslation('web_locate_failed').replace('{error}', errorMsg));
            }
        } catch (error) {
            console.error('定位推文失败:', error);
            alert(this.getTranslation('web_locate_failed').replace('{error}', error.message));
        }
    },

    // 刷新媒体索引
    async refreshCache() {
        if (this.isRefreshingCache) return;

        this.isRefreshingCache = true;

        try {
            const response = await fetch('/api/refresh_cache', {
                method: 'POST'
            });
            const data = await response.json();

            if (response.ok && data.success) {
                // 提示成功并刷新页面
                window.location.reload();
            } else {
                const errorMsg = data.error || this.getTranslation('web_unknown_error');
                alert(this.getTranslation('web_refresh_cache_failed').replace('{error}', errorMsg));
            }
        } catch (error) {
            console.error('刷新媒体索引失败:', error);
            alert(this.getTranslation('web_refresh_cache_failed').replace('{error}', error.message));
        } finally {
            this.isRefreshingCache = false;
        }
    },

    async waitForServer(timeoutMs = 30000) {
        const deadline = Date.now() + timeoutMs;
        await new Promise(resolve => setTimeout(resolve, 1000));
        while (Date.now() < deadline) {
            try {
                const response = await fetch('/api/config', { cache: 'no-store' });
                if (response.ok) return;
            } catch (error) {
                // 还没起来，继续等
            }
            await new Promise(resolve => setTimeout(resolve, 500));
        }
    },

    // 重启 Web 服务器（与 MainWindow 的 restart_web_btn 行为一致）
    async restartServer() {
        if (this.isRestarting) return;

        this.isRestarting = true;

        try {
            const response = await fetch('/api/restart', {
                method: 'POST'
            });
            const data = await response.json();

            if (response.ok && data.success) {
                // 后台服务按进程重启，要等新进程开始监听再刷新
                if (data.relaunching) await this.waitForServer();
                window.location.reload();
            } else {
                const errorMsg = data.error || this.getTranslation('web_unknown_error');
                alert(this.getTranslation('web_restart_failed').replace('{error}', errorMsg));
            }
        } catch (error) {
            console.error('重启服务器失败:', error);
            alert(this.getTranslation('web_restart_failed').replace('{error}', error.message));
        } finally {
            this.isRestarting = false;
        }
    },

    // 退出并重启整个 twegui 主程序
    async restartMainApp() {
        if (this.isRestartingMainApp) return;
        if (!confirm(this.getTranslation('web_restart_main_app_confirm'))) return;

        this.isRestartingMainApp = true;

        try {
            const response = await fetch('/api/restart_app', {
                method: 'POST'
            });
            const data = await response.json();

            if (response.ok && data.success) {
                alert(this.getTranslation('web_restart_main_app_started'));
            } else {
                const errorMsg = data.error || this.getTranslation('web_unknown_error');
                alert(this.getTranslation('web_restart_main_app_failed').replace('{error}', errorMsg));
            }
        } catch (error) {
            console.error('重启主程序失败:', error);
            alert(this.getTranslation('web_restart_main_app_failed').replace('{error}', error.message));
        } finally {
            this.isRestartingMainApp = false;
        }
    },
};
