# The Jobline server. Build it from this folder:
#   docker build --build-arg BUILD=$(git rev-parse HEAD) -t jobline .
FROM golang:1.27.5-alpine3.24 AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY cmd cmd
COPY internal internal
ARG BUILD=unknown
RUN CGO_ENABLED=0 go build -trimpath \
    -ldflags "-s -w -X jobline/server/internal/version.build=${BUILD}" -o /jobline ./cmd/jobline

FROM alpine:3.24
RUN adduser -D -H -u 10001 jobline
COPY --from=build /jobline /usr/local/bin/jobline
USER jobline
ENTRYPOINT ["jobline"]
CMD ["serve"]
