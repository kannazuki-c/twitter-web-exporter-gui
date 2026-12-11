// 媒体下载

export default {

    // ===== 下载媒体相关方法 =====

    // 打开下载对话框
    async openDownloadDialog() {
        // 避免打开瞬间渲染到上一次残留状态（例如 completed/error/stopped）
        this.downloadState = 'loading';
        this.downloadError = '';
        this.downloadFailedItems = [];
        this.downloadDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        await this.$nextTick();

        // 若后端正在下载，优先恢复进度展示（避免被 loadDownloadTasks 覆盖回 idle）
        let resumedDownload = false;
        try {
            const statusResponse = await fetch('/api/download/status');
            const statusData = await statusResponse.json();
            this.downloadTotal = statusData.total || 0;
            this.downloadCompleted = statusData.completed || 0;
            this.downloadFailed = statusData.failed || 0;
            this.downloadFailedItems = Array.isArray(statusData.failed_items) ? statusData.failed_items : [];
            if (statusData.state === 'downloading') {
                this.downloadState = 'downloading';
                resumedDownload = true;
                this.startDownloadTracking();
            }
        } catch (error) {
            // 忽略状态同步错误
        }

        // 从配置读取批号和现有目录
        try {
            const response = await fetch('/api/download/config');
            const data = await response.json();
            this.downloadBatchNumber = data.batch_number || '1';
            this.downloadExistingDirs = data.existing_dirs || [];
            this.downloadBasePath = data.base_path || '';
            this.downloadPbs404RetryEnabled = (data.pbs_404_retry_enabled !== undefined) ? !!data.pbs_404_retry_enabled : true;
        } catch (error) {
            console.error('获取下载配置失败:', error);
        }

        // 获取待下载任务。恢复进度后任务可能已经结束，结果要留在界面上
        if (!resumedDownload) {
            await this.loadDownloadTasks();
        }
    },

    // 关闭下载对话框
    closeDownloadDialog() {
        this.downloadDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
        // 停止轮询
        this.downloadTracking = false;
    },

    // 加载待下载任务
    async loadDownloadTasks() {
        this.downloadState = 'loading';
        try {
            const response = await fetch('/api/download/tasks');
            const data = await response.json();

            if (data.success) {
                this.downloadPhotoCount = data.photo_count;
                this.downloadVideoCount = data.video_count;
                const photoTasks = Array.isArray(data.photo_tasks) ? data.photo_tasks : [];
                const videoTasks = Array.isArray(data.video_tasks) ? data.video_tasks : [];
                this.downloadFirstPhotoTweetId = this.getFirstDownloadTaskRecordId(photoTasks);
                this.downloadFirstVideoTweetId = this.getFirstDownloadTaskRecordId(videoTasks);
                this.downloadFailedItems = [];
                this.downloadState = 'idle';
            } else {
                this.downloadState = 'error';
                this.downloadError = data.error || this.getTranslation('web_unknown_error');
            }
        } catch (error) {
            this.downloadState = 'error';
            this.downloadError = error.message;
        }
    },

    // 开始下载
    async startDownload() {
        // 避免重复提交（按钮被移除前可能会发生连点）
        if (this.downloadState !== 'idle') return;
        try {
            // 先切换到“提交中”，让用户立刻看到反馈，并禁用开始按钮入口
            this.downloadState = 'starting';
            this.downloadError = '';
            await this.$nextTick();

            const response = await fetch('/api/download/start', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    batch_number: this.downloadBatchNumber || '1',
                    type: this.downloadType,
                    pbs_404_retry_enabled: this.downloadPbs404RetryEnabled
                })
            });
            const data = await response.json();

            if (response.ok && data.success) {
                this.downloadState = 'downloading';
                this.downloadTotal = data.total;
                this.downloadCompleted = 0;
                this.downloadFailed = 0;
                this.downloadFailedItems = [];
                // 开始轮询状态
                this.startDownloadTracking();
            } else {
                this.downloadState = 'error';
                this.downloadError = data.error || this.getTranslation('web_unknown_error');
            }
        } catch (error) {
            this.downloadState = 'error';
            this.downloadError = error.message;
        }
    },

    // 停止下载
    async stopDownload() {
        try {
            // 先停止轮询
            this.downloadTracking = false;

            await fetch('/api/download/stop', { method: 'POST' });
            this.downloadState = 'stopped';
        } catch (error) {
            console.error('停止下载失败:', error);
        }
    },

    // 开始跟随下载状态
    startDownloadTracking() {
        this.downloadTracking = true;
        this.pollDownloadStatus();
    },

    // 查询一次下载状态
    async pollDownloadStatus() {
        try {
            const response = await fetch('/api/download/status');
            this.applyDownloadStatus(await response.json());
        } catch (error) {
            console.error('获取下载状态失败:', error);
        }
    },

    applyDownloadStatus(data) {
        this.downloadTotal = data.total || 0;
        this.downloadCompleted = data.completed;
        this.downloadFailed = data.failed;
        this.downloadFailedItems = Array.isArray(data.failed_items) ? data.failed_items : [];

        if (data.state === 'downloading') {
            this.downloadState = 'downloading';
        } else if (data.state === 'completed') {
            this.downloadState = 'completed';
            this.downloadTracking = false;
        } else if (data.state === 'error') {
            this.downloadState = 'error';
            this.downloadError = data.message;
            this.downloadTracking = false;
        } else if (data.state === 'stopped' || data.state === 'idle') {
            this.downloadState = data.state === 'stopped' ? 'stopped' : 'idle';
            this.downloadTracking = false;
        }
    },

    // 重置下载状态
    resetDownloadState() {
        this.downloadState = 'idle';
        this.downloadPhotoCount = 0;
        this.downloadVideoCount = 0;
        this.downloadFirstPhotoTweetId = '';
        this.downloadFirstVideoTweetId = '';
        this.downloadTotal = 0;
        this.downloadCompleted = 0;
        this.downloadFailed = 0;
        this.downloadFailedItems = [];
        this.downloadError = '';
        this.downloadExistingDirs = [];
    },

    // 从下载任务列表中提取首个可定位推文 ID
    getFirstDownloadTaskRecordId(tasks) {
        if (!Array.isArray(tasks) || tasks.length === 0) return '';
        for (const task of tasks) {
            const recordId = task && task.record_id ? String(task.record_id).trim() : '';
            if (recordId) return recordId;
        }
        return '';
    },

    // 从下载统计中直接定位到首个待下载媒体推文
    async locateFirstUndownloadedFromDownloadDialog(mediaType) {
        const targetTweetId = mediaType === 'video'
            ? this.downloadFirstVideoTweetId
            : this.downloadFirstPhotoTweetId;
        if (!targetTweetId) return;

        // 先关闭模态窗，再定位到时间线
        this.closeDownloadDialog();
        this.viewMode = 'timeline';
        await this.locateMediaInTimeline(targetTweetId);
    },

    // 从现有目录提取批号
    onExistingDirSelect(dirName) {
        if (!dirName) return;
        // 尝试从目录名提取批号（格式如 2025.G31）
        const match = dirName.match(/\.G(\d+)$/);
        if (match) {
            this.downloadBatchNumber = match[1];
        }
    },
};
