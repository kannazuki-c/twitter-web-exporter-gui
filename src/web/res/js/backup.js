// 备份同步

export default {

    // ===== 备份同步相关方法 =====

    // 打开备份对话框
    async openBackupDialog() {
        // 避免打开瞬间渲染到上一次残留状态
        this.backupState = 'checking';
        this.backupResults = [];
        this.backupNeedsSyncCount = 0;
        this.backupTotal = 0;
        this.backupCompleted = 0;
        this.backupOverallPercentage = 0;
        this.backupCurrentTotalFiles = 0;
        this.backupCurrentCompletedFiles = 0;
        this.backupCurrentPercentage = 0;
        this.backupMessage = '';
        this.backupCurrentDest = '';
        this.backupCurrentFile = '';
        this.backupError = '';
        this.backupTracking = false;
        this.backupDialogOpen = true;
        document.documentElement.classList.add('modal-open');
        await this.$nextTick();

        // 若后端正在同步，优先恢复进度展示并开始轮询
        try {
            const progressResponse = await fetch('/api/backup/progress');
            const progressData = await progressResponse.json();
            this.backupTotal = progressData.total || 0;
            this.backupCompleted = progressData.completed || 0;
            this.backupOverallPercentage = progressData.overall_percentage;
            this.backupCurrentTotalFiles = progressData.current_total_files;
            this.backupCurrentCompletedFiles = progressData.current_completed_files;
            this.backupCurrentPercentage = progressData.current_percentage;
            this.backupMessage = progressData.message;
            this.backupCurrentDest = progressData.current_dest || '';
            this.backupCurrentFile = progressData.current_file || '';
            if (progressData.state === 'syncing') {
                this.backupState = 'syncing';
                this.startBackupTracking();
                return;
            }
        } catch (e) {
            // 忽略进度同步错误
        }

        await this.checkBackupStatus();
    },

    // 关闭备份对话框
    closeBackupDialog() {
        this.backupDialogOpen = false;
        document.documentElement.classList.remove('modal-open');
        this.backupTracking = false;
    },

    // 重置备份状态
    resetBackupState() {
        this.backupState = 'idle';
        this.backupResults = [];
        this.backupNeedsSyncCount = 0;
        this.backupTotal = 0;
        this.backupCompleted = 0;
        this.backupOverallPercentage = 0;
        this.backupCurrentTotalFiles = 0;
        this.backupCurrentCompletedFiles = 0;
        this.backupCurrentPercentage = 0;
        this.backupMessage = '';
        this.backupCurrentDest = '';
        this.backupCurrentFile = '';
        this.backupError = '';
        this.backupTracking = false;
    },

    // 检查备份状态
    async checkBackupStatus() {
        this.backupState = 'checking';
        try {
            const response = await fetch('/api/backup/check');
            const data = await response.json();

            if (data.success) {
                this.backupResults = data.results;
                this.backupNeedsSyncCount = data.needs_sync_count;
                this.backupState = 'idle';
            } else {
                this.backupError = data.error || 'Unknown error';
                this.backupState = 'error';
            }
        } catch (error) {
            this.backupError = error.message;
            this.backupState = 'error';
        }
    },

    // 开始备份同步
    async startBackupSync() {
        this.backupState = 'syncing';
        this.backupCompleted = 0;
        this.backupTotal = this.backupNeedsSyncCount;
        this.backupOverallPercentage = 0;
        this.backupCurrentTotalFiles = 0;
        this.backupCurrentCompletedFiles = 0;
        this.backupCurrentPercentage = 0;
        this.backupMessage = '';

        try {
            const response = await fetch('/api/backup/sync', {
                method: 'POST'
            });
            const data = await response.json();

            if (data.success) {
                this.backupTotal = data.total;
                this.startBackupTracking();
            } else {
                this.backupError = data.error || 'Unknown error';
                this.backupState = 'error';
            }
        } catch (error) {
            this.backupError = error.message;
            this.backupState = 'error';
        }
    },

    // 跟随备份进度。先主动查询一次：任务可能在开始跟随之前就结束了，事件不会再推
    startBackupTracking() {
        this.backupTracking = true;
        this.pollBackupProgress();
    },

    async pollBackupProgress() {
        try {
            const response = await fetch('/api/backup/progress');
            this.applyBackupProgress(await response.json());
        } catch (error) {
            console.error('获取备份进度失败:', error);
        }
    },

    // 应用备份进度
    applyBackupProgress(data) {
        this.backupCompleted = data.completed;
        this.backupCurrentDest = data.current_dest;
        this.backupCurrentFile = data.current_file;
        this.backupOverallPercentage = data.overall_percentage;
        this.backupCurrentTotalFiles = data.current_total_files;
        this.backupCurrentCompletedFiles = data.current_completed_files;
        this.backupCurrentPercentage = data.current_percentage;
        this.backupMessage = data.message;

        if (data.state === 'completed') {
            this.backupState = 'completed';
            this.backupTracking = false;
        } else if (data.state === 'error') {
            this.backupError = data.message;
            this.backupState = 'error';
            this.backupTracking = false;
        } else if (data.state === 'stopped') {
            this.backupState = 'cancelled';
            this.backupTracking = false;
        }
    },

    // 取消备份同步
    async cancelBackupSync() {
        try {
            await fetch('/api/backup/cancel', { method: 'POST' });
            this.backupState = 'cancelled';
            this.backupTracking = false;
        } catch (error) {
            // 忽略取消错误
        }
    },
};
