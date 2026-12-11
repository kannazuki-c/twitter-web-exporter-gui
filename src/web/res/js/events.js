// 后台任务事件流：/api/events 推送各任务的状态，取代对 /status 接口的定时轮询

export default {
    // 建立事件流，并在页面隐藏时断开：手机上省电省流量，也避免多个标签页占满浏览器的并发连接数。
    // 重新连接时服务端会先推送全部任务的当前状态，所以隐藏期间的变化不会丢失
    initJobEvents() {
        if (!this.isAdmin) return;
        this.startJobEvents();
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'hidden') {
                this.stopJobEvents();
            } else {
                this.startJobEvents();
            }
        });
    },

    startJobEvents() {
        if (this.jobEventSource) return;
        const source = new EventSource('/api/events');
        source.addEventListener('job', (event) => {
            try {
                const { kind, status } = JSON.parse(event.data || '{}');
                this.onJobEvent(kind, status);
            } catch (e) {
                console.error('解析任务事件失败:', e);
            }
        });
        source.onerror = () => {
            // 普通断线浏览器会自动重连；401/403/5xx 时连接会被永久关闭，要自己重试
            if (source.readyState === EventSource.CLOSED && this.jobEventSource === source) {
                this.jobEventSource = null;
                setTimeout(() => {
                    if (document.visibilityState !== 'hidden') this.startJobEvents();
                }, 5000);
            }
        };
        this.jobEventSource = source;
    },

    stopJobEvents() {
        if (this.jobEventSource) {
            this.jobEventSource.close();
            this.jobEventSource = null;
        }
    },

    onJobEvent(kind, status) {
        if (!kind || !status) return;
        this.jobStatuses = { ...this.jobStatuses, [kind]: status };

        if (kind === 'download' && this.downloadTracking) {
            this.applyDownloadStatus(status);
        } else if (kind === 'backup' && this.backupTracking) {
            this.applyBackupProgress(status);
        } else if (kind === 'integrity' && this.integrityTracking) {
            this.onIntegrityStatus(status);
        }
    },
};
