package health_test

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"jobline/server/internal/health"
)

func fine(context.Context) error { return nil }

func ready(t *testing.T, checks map[string]health.Check, mayKnow bool) (int, string, time.Duration) {
	t.Helper()
	handler := health.Ready(health.NewReadiness(checks), func(*http.Request) bool { return mayKnow })
	answer := httptest.NewRecorder()
	start := time.Now()
	handler(answer, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/readyz", http.NoBody))
	return answer.Code, answer.Body.String(), time.Since(start)
}

func TestReadyNamesWhatFailsOnlyToThoseWhoMayKnow(t *testing.T) {
	checks := map[string]health.Check{
		"database": func(context.Context) error { return errors.New("refused") }, "lock": fine,
	}
	status, body, _ := ready(t, checks, true)
	if status != http.StatusServiceUnavailable || !strings.Contains(body, `"database":{"ok":false`) || !strings.Contains(body, `"lock":{"ok":true`) {
		t.Errorf("%d %s", status, body)
	}
	status, body, _ = ready(t, checks, false)
	if status != http.StatusServiceUnavailable || strings.TrimSpace(body) != `{"status":"unavailable"}` {
		t.Errorf("a stranger was told: %d %s", status, body)
	}
}

func TestAHangingCheckIsCutOffWithinTwoSeconds(t *testing.T) {
	hang := func(context.Context) error { select {} }
	status, body, took := ready(t, map[string]health.Check{"database": hang, "lock": fine}, true)
	if status != http.StatusServiceUnavailable || took > 2*time.Second {
		t.Errorf("%d after %s: %s", status, took, body)
	}
}

func TestManyQuestionsAreOneCheck(t *testing.T) {
	var runs atomic.Int32
	readiness := health.NewReadiness(map[string]health.Check{"database": func(context.Context) error { runs.Add(1); return nil }})
	for range 50 {
		if !readiness.Report(t.Context()).Ready {
			t.Fatal("not ready")
		}
	}
	if runs.Load() != 1 {
		t.Errorf("checked %d times", runs.Load())
	}
}

func TestAliveSaysWhichProgramThisIs(t *testing.T) {
	answer := httptest.NewRecorder()
	health.Alive("1.2.3", "abc")(answer, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/healthz", http.NoBody))
	if answer.Code != http.StatusOK || !strings.Contains(answer.Body.String(), `"version":"1.2.3"`) || !strings.Contains(answer.Body.String(), `"build":"abc"`) {
		t.Errorf("%d %s", answer.Code, answer.Body)
	}
}
