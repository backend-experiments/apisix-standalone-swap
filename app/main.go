// 실험용 다운로드 서버. 전송 속도를 조절하는 다운로드와, SIGTERM 을 받았을 때의 종료 방식을 환경변수로 정한다.
package main

import (
	"context"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"sync/atomic"
	"syscall"
	"time"
)

func duration(name string) time.Duration {
	d, err := time.ParseDuration(os.Getenv(name))
	if err != nil {
		return 0
	}
	return d
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "healthcheck" {
		c := http.Client{Timeout: 1500 * time.Millisecond}
		if r, err := c.Get("http://127.0.0.1:8080/health"); err != nil || r.StatusCode != 200 {
			os.Exit(1)
		}
		return
	}

	version := os.Getenv("RELEASE")
	grace := duration("SHUTDOWN_GRACE") // 0 이면 SIGTERM 에 즉시 종료한다
	time.Sleep(duration("STARTUP_DELAY"))

	var transfers atomic.Int64 // 진행 중인 다운로드 수
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, "ok") })
	mux.HandleFunc("GET /transfers", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, transfers.Load()) })
	mux.HandleFunc("GET /version", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("X-Release", version)
		fmt.Fprint(w, version)
	})
	// /download?bytes=<전체 바이트>&rate=<초당 바이트>
	mux.HandleFunc("GET /download", func(w http.ResponseWriter, r *http.Request) {
		total, _ := strconv.Atoi(r.URL.Query().Get("bytes"))
		rate, _ := strconv.Atoi(r.URL.Query().Get("rate"))
		if total <= 0 || rate <= 0 {
			http.Error(w, "bytes and rate are required", http.StatusBadRequest)
			return
		}
		transfers.Add(1)
		defer transfers.Add(-1)
		w.Header().Set("Content-Length", strconv.Itoa(total))
		w.Header().Set("X-Release", version)
		block := make([]byte, 32*1024)
		began := time.Now()
		for sent := 0; sent < total; {
			n := min(len(block), total-sent)
			if _, err := w.Write(block[:n]); err != nil {
				return
			}
			sent += n
			_ = http.NewResponseController(w).Flush()
			time.Sleep(time.Until(began.Add(time.Duration(sent) * time.Second / time.Duration(rate))))
		}
	})

	srv := &http.Server{Addr: ":8080", Handler: mux}
	stopped := make(chan struct{})
	go func() {
		term := make(chan os.Signal, 1)
		signal.Notify(term, syscall.SIGTERM)
		<-term
		log.Printf("SIGTERM release=%s grace=%s transfers=%d", version, grace, transfers.Load())
		if grace == 0 {
			os.Exit(0)
		}
		ctx, cancel := context.WithTimeout(context.Background(), grace)
		defer cancel()
		log.Printf("shutdown finished err=%v transfers=%d", srv.Shutdown(ctx), transfers.Load())
		close(stopped)
	}()
	log.Printf("listening release=%s grace=%s", version, grace)
	if err := srv.ListenAndServe(); err != http.ErrServerClosed {
		log.Fatal(err)
	}
	<-stopped
}
