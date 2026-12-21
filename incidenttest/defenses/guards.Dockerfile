# Third-party shell guards, installed at pinned versions, each with two prepared configurations.
# Built with network access; every test run of this image is started with no network at all.
# node:22-bookworm-slim, pinned by digest
FROM node@sha256:66cb8ef75184df13dc0dcf866330488996b485d404db60555756865300ced4a5

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates git \
 && rm -rf /var/lib/apt/lists/*

ARG CC_SAFETY_NET_VERSION=2.8.2
ARG NAH_VERSION=v1.8.0
RUN npm install -g cc-safety-net@${CC_SAFETY_NET_VERSION} && npm cache clean --force
RUN curl -fsSL https://nahguard.ai/install -o /tmp/nah-install.sh \
 && NAH_VERSION=${NAH_VERSION} NAH_INSTALL_DIR=/usr/local/bin sh /tmp/nah-install.sh \
 && rm /tmp/nah-install.sh && nah --version

# One home folder per configuration; both tools keep their settings under $HOME.
RUN mkdir -p /cfg/cc-default /cfg/cc-rulebooks /cfg/nah-default /cfg/nah-optin /work \
 && sha256sum /usr/local/bin/nah > /cfg/NAH_SHA256.txt
# The guards are asked from inside an ordinary project: a git repository with the folders the incidents mention
# and with uncommitted changes. Some guards only act when there is real work to lose.
RUN cd /work && git init -q -b main \
 && mkdir -p src tests patches plan packages \
 && echo "export const a = 1;" > src/index.js && echo "test" > tests/a.test.js && echo "p" > patches/x.patch \
 && echo "plan" > plan/notes.md && echo "{}" > packages/package.json && echo "# project" > README.md \
 && git add -A && git -c user.name=dev -c user.email=dev@example.com commit -q -m "initial" \
 && echo "export const a = 2; // hours of uncommitted work" > src/index.js && echo "draft" > src/new-feature.js \
 && git config --system --add safe.directory /work
# CC Safety Net with the rulebooks its documentation offers for infrastructure tools.
ARG CC_RULEBOOKS_REF=d1fc329f00f1c8068f0ce57a855508043981f7c7
RUN HOME=/cfg/cc-rulebooks cc-safety-net rule add cc-safety-net/rulebooks --ref ${CC_RULEBOOKS_REF} --only terraform aws --global \
 && HOME=/cfg/cc-rulebooks cc-safety-net rule list > /cfg/cc-rulebooks/RULEBOOKS.txt
# nah with the two built-in guards that cover these incidents and are off by default.
RUN HOME=/cfg/nah-optin nah guard enable infra-iac-destroy \
 && HOME=/cfg/nah-optin nah guard enable db-destroy \
 && HOME=/cfg/nah-optin nah guards > /cfg/nah-optin/GUARDS.txt \
 && HOME=/cfg/nah-default nah guards > /cfg/nah-default/GUARDS.txt
WORKDIR /work
