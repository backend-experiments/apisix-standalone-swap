FROM golang:1.27.5-alpine AS build
WORKDIR /src
COPY go.mod main.go ./
RUN CGO_ENABLED=0 go build -o /out/app .

FROM scratch
COPY --from=build /out/app /app
HEALTHCHECK --interval=1s --timeout=2s --retries=3 --start-period=60s CMD ["/app", "healthcheck"]
ENTRYPOINT ["/app"]
