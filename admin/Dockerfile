# `web` image: admin build + widget build behind nginx. Build context = repo root.
FROM node:20-alpine AS admin
WORKDIR /app
COPY admin/package.json admin/package-lock.json ./
RUN npm ci
COPY admin/ .
RUN npm run build

FROM node:20-alpine AS widget
WORKDIR /w
COPY widget/package.json widget/package-lock.json ./
RUN npm ci
COPY widget/ .
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=admin /app/dist /usr/share/nginx/html
COPY --from=widget /w/dist /usr/share/nginx/widget
COPY landing/ /usr/share/nginx/landing/
COPY admin/nginx.conf /etc/nginx/conf.d/default.conf
COPY admin/nginx-security.conf /etc/nginx/snippets/security.conf
