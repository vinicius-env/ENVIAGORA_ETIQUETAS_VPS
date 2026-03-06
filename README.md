# Enviagora Etiquetas — versão VPS

Aplicação pronta para deploy em VPS com:

- login multiusuário
- controle admin
- histórico de uploads
- fila de processamento com worker separado
- API pública via API key
- export XLSX por job
- logs estruturados
- monitoramento via `/health` e `/metrics`
- Docker + Docker Compose + Nginx

## Stack

- FastAPI
- PostgreSQL
- Redis
- Dramatiq
- Nginx
- Prometheus metrics

## Subir localmente

1. Copie `.env.example` para `.env`
2. Ajuste `SECRET_KEY`
3. Rode:

```bash
docker compose up --build -d
```

4. Acesse:

- app: `http://SEU_IP/`
- health: `http://SEU_IP/health`
- métricas: `http://SEU_IP/metrics`

## Login inicial

- usuário: `admin`
- senha: `admin123`

Troque a senha criando um novo usuário admin e desativando o padrão depois.

## API pública

1. Entre como admin
2. Vá em Administração
3. Gere uma API key
4. Use:

```bash
curl -X POST "http://SEU_IP/api/v1/jobs" \
  -H "X-API-Key: SUA_CHAVE" \
  -F "batch_name=lote_api" \
  -F "files=@arquivo1.pdf" \
  -F "files=@arquivo2.pdf"
```

Consultar status:

```bash
curl -H "X-API-Key: SUA_CHAVE" http://SEU_IP/api/v1/jobs/JOB_ID
```

## Observação de performance

A arquitetura foi ajustada para alto volume, com fila + paralelismo + extração otimizada. Ainda assim, o número exato de `3000 PDFs/min` depende de:

- CPU da VPS
- RAM disponível
- tipo/tamanho dos PDFs
- quantidade de páginas
- presença de QR/barcode

Ou seja: a aplicação está preparada para escalar, mas essa taxa precisa ser validada em benchmark real com sua massa de arquivos.
