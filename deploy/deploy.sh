#!/bin/sh

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROJECT_DIR=$(dirname "$SCRIPT_DIR")
STATE_DIR=${STATE_DIRECTORY:-/var/lib/rayquaza-deploy}
FAILED_IMAGE_FILE="$STATE_DIR/failed-image-id"

log() {
    printf '%s | %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*"
}

line_count() {
    printf '%s\n' "$1" | awk 'NF { count++ } END { print count+0 }'
}

cd "$PROJECT_DIR"

services=$(docker compose config --services)
images=$(docker compose config --images)
image_refs=$(printf '%s\n' "$images" | sort -u)

if [ -z "$services" ] || [ -z "$image_refs" ]; then
    log "Compose nao encontrou servicos ou imagens."
    exit 1
fi

if [ "$(line_count "$image_refs")" -ne 1 ]; then
    log "O updater espera que todos os servicos usem a mesma imagem GHCR."
    exit 1
fi

image_ref=$(printf '%s\n' "$image_refs" | sed -n '1p')
image_repository=${image_ref%:*}
service_count=$(line_count "$services")
container_ids=$(docker compose ps --all --quiet)
container_count=$(line_count "$container_ids")
current_image_ids=""

for container_id in $container_ids; do
    current_image_id=$(docker inspect --format '{{.Image}}' "$container_id")
    current_image_ids="${current_image_ids}${current_image_id}
"
done

current_image_ids=$(printf '%s\n' "$current_image_ids" | sed '/^$/d' | sort -u)
current_image_count=$(line_count "$current_image_ids")

if [ "$current_image_count" -gt 1 ]; then
    log "Os containers estao em versoes diferentes; deploy automatico cancelado."
    exit 1
fi

previous_image_id=$(printf '%s\n' "$current_image_ids" | sed -n '1p')

log "Consultando imagens do GHCR."
if ! docker compose pull; then
    log "Pull falhou; os containers atuais foram mantidos."
    exit 1
fi

target_image_id=$(docker image inspect --format '{{.Id}}' "$image_ref")

if [ -f "$FAILED_IMAGE_FILE" ] && [ "$(cat "$FAILED_IMAGE_FILE")" = "$target_image_id" ]; then
    log "Esta imagem ja falhou no healthcheck; aguardando uma nova publicacao."
    exit 0
fi

if [ "$container_count" -eq "$service_count" ] && [ "$current_image_ids" = "$target_image_id" ]; then
    log "Imagem sem alteracoes; nenhum container sera reiniciado."
    exit 0
fi

if [ -n "$previous_image_id" ]; then
    docker tag "$previous_image_id" "${image_repository}:rollback"
fi

log "Imagem nova encontrada; atualizando e aguardando healthchecks."
if docker compose up -d --no-build --wait --wait-timeout 180; then
    rm -f "$FAILED_IMAGE_FILE"
    docker compose ps
    log "Atualizacao concluida e saudavel."
    exit 0
fi

log "Atualizacao falhou; iniciando rollback."
if [ -z "$previous_image_id" ]; then
    log "Nao havia imagem anterior para rollback."
    exit 1
fi

if IMAGE_TAG=rollback docker compose up -d --no-build --pull never --wait --wait-timeout 180; then
    if mkdir -p "$STATE_DIR" && printf '%s\n' "$target_image_id" > "$FAILED_IMAGE_FILE"; then
        log "Rollback concluido; imagem com falha sera ignorada ate nova publicacao."
    else
        log "Rollback concluido, mas nao foi possivel registrar a imagem com falha."
    fi
else
    log "Rollback tambem falhou; intervencao manual necessaria."
fi

exit 1
