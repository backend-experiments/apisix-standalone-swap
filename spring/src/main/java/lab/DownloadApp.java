package lab;

import java.util.concurrent.atomic.AtomicLong;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;

/** Go 앱(app/main.go)과 같은 엔드포인트. 종료 설정은 Spring Boot 기본값(graceful, 30초)을 그대로 쓴다. */
@SpringBootApplication
@RestController
public class DownloadApp {

  private static final String RELEASE = System.getenv("RELEASE");
  private final AtomicLong transfers = new AtomicLong();

  public static void main(String[] args) {
    SpringApplication.run(DownloadApp.class, args);
  }

  @GetMapping("/health")
  String health() {
    return "ok";
  }

  @GetMapping("/transfers")
  String transfers() {
    return Long.toString(transfers.get());
  }

  @GetMapping("/version")
  ResponseEntity<String> version() {
    return ResponseEntity.ok().header("X-Release", RELEASE).body(RELEASE);
  }

  @GetMapping("/download")
  ResponseEntity<StreamingResponseBody> download(@RequestParam long bytes, @RequestParam long rate) {
    transfers.incrementAndGet();
    StreamingResponseBody body = out -> {
      try {
        byte[] block = new byte[32 * 1024];
        long began = System.nanoTime();
        for (long sent = 0; sent < bytes; ) {
          int n = (int) Math.min(block.length, bytes - sent);
          out.write(block, 0, n);
          out.flush();
          sent += n;
          long ahead = began + sent * 1_000_000_000L / rate - System.nanoTime();
          if (ahead > 0) {
            Thread.sleep(ahead / 1_000_000, (int) (ahead % 1_000_000));
          }
        }
      } catch (InterruptedException e) {
        Thread.currentThread().interrupt();
      } finally {
        transfers.decrementAndGet();
      }
    };
    return ResponseEntity.ok().contentLength(bytes).header("X-Release", RELEASE).body(body);
  }
}
