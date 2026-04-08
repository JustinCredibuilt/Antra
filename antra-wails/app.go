package main

import (
	"context"
	"encoding/json"
	"os/exec"
	"runtime"
	"strings"
	"sync"
	"time"

	wailsRuntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

// App struct
type App struct {
	ctx            context.Context
	mu             sync.Mutex
	cancelDownload context.CancelFunc
	activeCmd      *exec.Cmd
	isStopping     bool
}

// NewApp creates a new App application struct
func NewApp() *App {
	return &App{}
}

// startup is called when the app starts. The context is saved
// so we can call the runtime methods
func (a *App) startup(ctx context.Context) {
	a.ctx = ctx

	// Kick off the background sync watchdog.
	// It checks on startup and then every hour whether a scheduled
	// Spotify sync is overdue, and fires it automatically if so.
	go a.syncWatchdog()
}

// domReady is called after the frontend DOM has finished loading.
// We reveal the window here to avoid the white/unstyled flash that
// occurs when the window is shown before the Svelte app has mounted.
func (a *App) domReady(ctx context.Context) {
	wailsRuntime.WindowShow(ctx)
}

// shutdown is called when the application is closing.
// Clean up any running backend processes so we don't leave orphans.
func (a *App) shutdown(ctx context.Context) {
	_, cmd := a.detachActiveDownload()
	if cmd != nil {
		_ = killCommandTree(cmd)
	}

	// Windows-only fallback: kill by process name to catch any orphaned children
	if runtime.GOOS == "windows" {
		for _, name := range []string{"AntraBackend.exe", "slskd.exe"} {
			killer := exec.Command("taskkill", "/IM", name, "/F")
			hideProcess(killer)
			_ = killer.Run()
		}
	}
}

// syncWatchdog runs in a background goroutine for the lifetime of the app.
// It checks whether a scheduled Spotify sync is overdue every hour and
// triggers it automatically when it is.
func (a *App) syncWatchdog() {
	// Brief delay so the app finishes initialising before the first check.
	time.Sleep(5 * time.Second)

	ticker := time.NewTicker(1 * time.Hour)
	defer ticker.Stop()

	a.checkAndFireSync()

	for {
		select {
		case <-a.ctx.Done():
			return
		case <-ticker.C:
			a.checkAndFireSync()
		}
	}
}

// checkAndFireSync reads the sync state and triggers a background sync if overdue.
func (a *App) checkAndFireSync() {
	statusJSON := a.GetSyncStatus()

	var status map[string]interface{}
	if err := json.Unmarshal([]byte(statusJSON), &status); err != nil {
		return
	}

	enabled, _ := status["enabled"].(bool)
	if !enabled {
		return
	}

	hasCreds, _ := status["has_credentials"].(bool)
	if !hasCreds {
		return
	}

	// Determine whether the next_sync_at timestamp has passed.
	nextSyncRaw, _ := status["next_sync_at"].(string)
	if nextSyncRaw == "" {
		// Never synced — run now.
		a.fireSyncInBackground()
		return
	}

	nextSync, err := time.Parse(time.RFC3339Nano, nextSyncRaw)
	if err != nil {
		// Try without nanoseconds
		nextSync, err = time.Parse(time.RFC3339, nextSyncRaw)
		if err != nil {
			return
		}
	}

	if time.Now().UTC().After(nextSync) {
		a.fireSyncInBackground()
	}
}

// fireSyncInBackground runs a full Spotify sync in a goroutine and emits
// a frontend event when done so the UI can refresh the status panel.
func (a *App) fireSyncInBackground() {
	go func() {
		wailsRuntime.LogInfof(a.ctx, "[Sync] Scheduled sync starting...")
		wailsRuntime.EventsEmit(a.ctx, "sync-event", map[string]interface{}{
			"type":    "sync_started",
			"message": "Scheduled Spotify sync started",
		})

		result := a.RunSyncNow()

		var resultMap map[string]interface{}
		if err := json.Unmarshal([]byte(result), &resultMap); err != nil {
			resultMap = map[string]interface{}{"raw": result}
		}

		errMsg, hasErr := resultMap["error"].(string)
		if hasErr && strings.TrimSpace(errMsg) != "" {
			wailsRuntime.LogErrorf(a.ctx, "[Sync] Scheduled sync failed: %s", errMsg)
			wailsRuntime.EventsEmit(a.ctx, "sync-event", map[string]interface{}{
				"type":    "sync_failed",
				"message": errMsg,
			})
		} else {
			wailsRuntime.LogInfof(a.ctx, "[Sync] Scheduled sync complete: %s", result)
			wailsRuntime.EventsEmit(a.ctx, "sync-event", map[string]interface{}{
				"type":    "sync_completed",
				"result":  resultMap,
				"message": "Scheduled Spotify sync complete",
			})
		}
	}()
}
