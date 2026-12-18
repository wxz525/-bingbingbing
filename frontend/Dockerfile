# 前端多阶段构建：node 编译 -> nginx 托管静态文件 + 反向代理 /api。
# VITE_API_BASE_URL 默认 "/"，表示同源请求（由 nginx 转发到 backend:8000）。
FROM node:22-alpine AS build

WORKDIR /app

COPY package.json ./
RUN npm install --no-audit --no-fund

COPY tsconfig.json vite.config.ts index.html ./
COPY public ./public
COPY src ./src

ARG VITE_API_BASE_URL=/
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}

# 内部标注工具开关：默认 false，客户构建不包含内部标注入口。
# 仅内部环境的构建/部署显式传 true；后端仍需 INTERNAL_ANNOTATION_ENABLED + 角色校验。
ARG VITE_INTERNAL_ANNOTATION_ENABLED=false
ENV VITE_INTERNAL_ANNOTATION_ENABLED=${VITE_INTERNAL_ANNOTATION_ENABLED}

RUN npm run build

FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
