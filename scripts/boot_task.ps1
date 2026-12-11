# 注册或移除 twegui 的开机任务。由桌面窗口提权后调用，也可以手动运行。
#
#   -DryRun 只构造任务并打印配置，不注册，不需要管理员权限
param(
    [ValidateSet('Install', 'Uninstall')][string]$Action = 'Install',
    [string]$TaskName = 'twegui',
    [string]$Exe,
    [string]$Arguments = '--service',
    [string]$WorkDir,
    [string]$Account = "$env:USERDOMAIN\$env:USERNAME",
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

function Finish([int]$Code) {
    if (-not $DryRun) {
        Write-Host ''
        Read-Host '按回车键关闭此窗口'
    }
    exit $Code
}

function New-TweguiTask {
    # 开机后稍等一会儿，让网络和磁盘就绪
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT30S'
    $action = New-ScheduledTaskAction -Execute $Exe -Argument ($Arguments -replace "'", '"') -WorkingDirectory $WorkDir
    # 不限运行时长；进程异常退出时自动重启；不因使用电池而停止
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew -StartWhenAvailable `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -DontStopOnIdleEnd
    return @{ Action = $action; Trigger = $trigger; Settings = $settings }
}

try {
    if ($Action -eq 'Uninstall') {
        if ($DryRun) {
            Write-Host "将移除任务 $TaskName"
            exit 0
        }
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "已移除开机任务 $TaskName。正在运行的服务不受影响。"
        Finish 0
    }

    if (-not $Exe -or -not $WorkDir) { throw '缺少 -Exe 或 -WorkDir' }
    if (-not (Test-Path -LiteralPath $WorkDir)) { throw "目录不存在: $WorkDir" }

    $task = New-TweguiTask
    if ($DryRun) {
        Write-Host "账户: $Account"
        Write-Host "命令: $($task.Action.Execute) $($task.Action.Arguments)"
        Write-Host "目录: $($task.Action.WorkingDirectory)"
        Write-Host "延迟: $($task.Trigger.Delay)"
        Write-Host "时长限制: $($task.Settings.ExecutionTimeLimit)"
        Write-Host "重启: $($task.Settings.RestartCount) 次，间隔 $($task.Settings.RestartInterval)"
        exit 0
    }

    Write-Host "将以账户 $Account 注册开机任务 $TaskName"
    Write-Host '任务需要在无人登录时运行，请输入这个账户的 Windows 登录密码（不是 PIN）。'
    Write-Host '密码由 Windows 保存，twegui 不会读取或记录。'
    $credential = Get-Credential -UserName $Account -Message '用于开机时运行 twegui 后台服务'
    if (-not $credential) { throw '已取消' }

    # 用密码方式注册：只有这种方式下任务才能访问网络共享
    Register-ScheduledTask -TaskName $TaskName -Action $task.Action -Trigger $task.Trigger -Settings $task.Settings `
        -User $credential.UserName -Password $credential.GetNetworkCredential().Password `
        -RunLevel Limited -Force | Out-Null

    Write-Host ''
    Write-Host '开机任务已注册。下次开机后服务会自动运行，不需要登录桌面。'
    Finish 0
} catch {
    Write-Host ''
    Write-Host "操作失败: $($_.Exception.Message)" -ForegroundColor Red
    Finish 1
}
