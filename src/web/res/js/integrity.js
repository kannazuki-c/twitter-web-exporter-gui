// 媒体完整性检查

export default {

    getIntegrityReason(reason) {
        const key = 'web_integrity_reason_' + (reason || '');
        const text = this.getTranslation(key);
        return text === key ? (reason || '') : text;
    },

    formatIntegritySize(bytes) {
        const size = Number(bytes) || 0;
        if (size < 1024) return size + ' B';
        if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB';
        if (size < 1024 * 1024 * 1024) return (size / (1024 * 1024)).toFixed(1) + ' MB';
        return (size / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
    },

    getIntegrityErrorText(errorCode, fallback) {
        const codeMap = {
            busy: 'web_integrity_busy',
            no_media_dir: 'web_integrity_no_media_dir',
            ffprobe_missing: 'web_integrity_ffprobe_missing',
            invalid_mode: 'web_integrity_invalid_mode'
        };
        const key = codeMap[errorCode];
        if (key) return this.getTranslation(key);
        return fallback || this.getTranslation('web_unknown_error');
    },

    applyIntegrityStatus(data) {
        if (!data) return;
        this.integrityState = data.state || this.integrityState;
        this.integrityMode = data.mode || this.integrityMode;
        this.integrityTotal = data.total || 0;
        this.integrityChecked = data.checked || 0;
        this.integrityFailed = data.failed || 0;
        this.integrityError = data.error || '';
        const items = Array.isArray(data.items) ? data.items : [];
        this.integrityItems = items;
        if (!this.integritySelectionTouched) {
            this.integritySelectedPaths = items.map(item => item.rel_path);
        } else {
            const existing = new Set(items.map(item => item.rel_path));
            this.integritySelectedPaths = this.integritySelectedPaths.filter(path => existing.has(path));
        }
    },

    stopIntegrityTracking() {
        this.integrityTracking = false;
    },

    startIntegrityTracking() {
        this.integrityTracking = true;
        this.pollIntegrityStatus();
    },

    async pollIntegrityStatus() {
        try {
            const response = await fetch('/api/media_integrity/status');
            this.onIntegrityStatus(await response.json());
        } catch (error) {
            console.error('获取媒体完整性检查状态失败:', error);
        }
    },

    onIntegrityStatus(data) {
        this.applyIntegrityStatus(data);
        if (data.state && data.state !== 'running') {
            this.stopIntegrityTracking();
        }
    },

    resetIntegrityState() {
        this.stopIntegrityTracking();
        this.integrityState = 'idle';
        this.integrityMode = '';
        this.integrityTotal = 0;
        this.integrityChecked = 0;
        this.integrityFailed = 0;
        this.integrityItems = [];
        this.integritySelectedPaths = [];
        this.integritySelectionTouched = false;
        this.integrityError = '';
        this.integrityDeleting = false;
    },

    async openIntegrityDialog(mode) {
        if (this.integrityState === 'running' || this.integrityDeleting) {
            alert(this.getTranslation('web_integrity_busy'));
            return;
        }
        this.resetIntegrityState();
        this.integrityDialogOpen = true;
        this.integrityState = 'running';
        this.integrityMode = mode;
        document.documentElement.classList.add('modal-open');
        try {
            const response = await fetch('/api/media_integrity/start', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode })
            });
            const data = await response.json();
            if (!response.ok || data.success === false) {
                this.integrityState = 'error';
                this.integrityError = this.getIntegrityErrorText(
                    data.error_code,
                    data.error || this.getTranslation('web_unknown_error')
                );
                return;
            }
            this.applyIntegrityStatus(data);
            if (data.state === 'running') {
                this.startIntegrityTracking();
            }
        } catch (error) {
            this.integrityState = 'error';
            this.integrityError = error.message;
        }
    },

    async closeIntegrityDialog() {
        if (this.integrityState === 'running') {
            await this.cancelIntegrityCheck(false);
        }
        this.stopIntegrityTracking();
        this.integrityDialogOpen = false;
        if (!this.settingsDialogOpen) {
            document.documentElement.classList.remove('modal-open');
        }
        this.resetIntegrityState();
    },

    async cancelIntegrityCheck(keepDialog = true) {
        try {
            await fetch('/api/media_integrity/cancel', { method: 'POST' });
            await this.pollIntegrityStatus();
        } catch (error) {
            console.error('取消媒体完整性检查失败:', error);
        }
        if (!keepDialog) {
            this.stopIntegrityTracking();
        }
    },

    toggleIntegritySelectAll(checked) {
        this.integritySelectionTouched = true;
        this.integritySelectedPaths = checked
            ? this.integrityItems.map(item => item.rel_path)
            : [];
    },

    toggleIntegrityItem(relPath, checked) {
        this.integritySelectionTouched = true;
        const selected = new Set(this.integritySelectedPaths);
        if (checked) {
            selected.add(relPath);
        } else {
            selected.delete(relPath);
        }
        this.integritySelectedPaths = Array.from(selected);
    },

    async deleteIntegrityFiles() {
        if (this.integrityDeleting) return;
        if (!this.integritySelectedPaths.length) {
            alert(this.getTranslation('web_integrity_no_selection'));
            return;
        }
        const confirmText = this.getTranslation('web_integrity_delete_confirm')
            .replace('{count}', this.integritySelectedPaths.length);
        if (!confirm(confirmText)) return;

        this.integrityDeleting = true;
        try {
            const response = await fetch('/api/media_integrity/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ paths: this.integritySelectedPaths })
            });
            const data = await response.json();
            if (!response.ok || data.success === false) {
                alert(this.getTranslation('web_integrity_delete_failed').replace(
                    '{error}',
                    this.getIntegrityErrorText(data.error_code, data.error)
                ));
                return;
            }
            this.integritySelectionTouched = false;
            this.applyIntegrityStatus(data);
            const deleted = data.deleted || 0;
            const failed = Array.isArray(data.failed_deletes) ? data.failed_deletes.length : 0;
            if (failed > 0) {
                alert(this.getTranslation('web_integrity_delete_partial')
                    .replace('{deleted}', deleted)
                    .replace('{failed}', failed));
            } else {
                alert(this.getTranslation('web_integrity_delete_success').replace('{count}', deleted));
            }
        } catch (error) {
            alert(this.getTranslation('web_integrity_delete_failed').replace('{error}', error.message));
        } finally {
            this.integrityDeleting = false;
        }
    },
};
