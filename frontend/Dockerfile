FROM node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci && mkdir /dependency-notices && \
    find node_modules -type f \( -iname 'license*' -o -iname 'notice*' -o -iname 'copyright' \) \
      -exec cp --parents -t /dependency-notices {} +
COPY . .
RUN npm run build

FROM node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8
RUN --mount=type=bind,from=security_updates,target=/patches sh /patches/apply-bookworm.sh && \
    rm -rf /usr/local/lib/node_modules/npm /usr/local/bin/npm /usr/local/bin/npx
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build /dependency-notices /usr/share/doc/procurement-frontend/licenses
COPY app/fonts/OFL.txt /usr/share/doc/procurement-frontend/licenses/dm-sans/OFL.txt
USER node
CMD ["node", "server.js"]
