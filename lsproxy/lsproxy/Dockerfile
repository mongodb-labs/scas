FROM rust:1.88.0-slim-bookworm

# Set the working directory in the container
WORKDIR /usr/src/app

# Install runtime and development dependencies, Python, Node.js, PHP, and npm
# Note: Debian package versions are locked to Bookworm release to prevent unexpected updates
RUN apt-get update && apt-get install \
    -y --no-install-recommends \
    pkg-config \
    libssl-dev \
    libssl3 \
    ca-certificates \
    git \
    procps \
    python3 \
    python3-pip \
    python3-venv \
    curl \
    clangd \
    build-essential \
    gcc \
    g++ \
    php \
    php-xml \
    php-mbstring \
    php-curl \
    php-zip \
    unzip \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Install Composer (pinned version)
# Version: 2.9.5 (released 2026-01-29)
RUN curl -sS https://getcomposer.org/installer | php -- --install-dir=/usr/local/bin --filename=composer --version=2.9.5

# Install PHPActor (pinned to specific commit)
# Commit: cb25ad263b9d3aa87f98a6040bdc3194d715766c (tag: 2025.12.21.0-30-gcb25ad26)
RUN cd /usr/src && \
    git clone https://github.com/phpactor/phpactor.git && \
    cd /usr/src/phpactor && \
    git checkout cb25ad263b9d3aa87f98a6040bdc3194d715766c && \
    composer install

ENV PATH="/usr/src/phpactor/bin:${PATH}"

# Config Python
RUN ln -sf /usr/bin/python3 /usr/bin/python
RUN rm /usr/lib/python3.11/EXTERNALLY-MANAGED

# Install Java
RUN apt-get update && \
    apt-get install -y --no-install-recommends wget gnupg software-properties-common && \
    wget -O - https://packages.adoptium.net/artifactory/api/gpg/key/public | apt-key add - && \
    echo "deb https://packages.adoptium.net/artifactory/deb $(awk -F= '/^VERSION_CODENAME/{print$2}' /etc/os-release) main" | tee /etc/apt/sources.list.d/adoptium.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
    temurin-21-jdk \
    gradle \
    maven \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && \
    curl -L -o /tmp/jdt-language-server.tar.gz 'https://download.eclipse.org/jdtls/snapshots/jdt-language-server-1.58.0-202603241113.tar.gz' && \
    mkdir -p /opt/jdtls && \
    tar -xzf /tmp/jdt-language-server.tar.gz -C /opt/jdtls --no-same-owner && \
    rm /tmp/jdt-language-server.tar.gz

# Add jdtls to PATH
ENV PATH="/opt/jdtls/bin:${PATH}"
RUN chmod -R +rw /opt/jdtls/config_*

# Install rust-analyzer and rustfmt
RUN rustup component add rust-analyzer
RUN rustup component add rustfmt

# Install coverage tools
RUN cargo install cargo-llvm-cov --version 0.8.5
RUN rustup component add llvm-tools-preview

# Install jedi python language server, ast grep for tree sitter (pinned versions)
# basedpyright is the default Python LSP (richer semantic tokens, proper declaration
# modifiers); jedi-language-server is kept for fallback via LSPROXY_PYTHON_SERVER=jedi.
RUN pip install jedi-language-server==0.46.0 ast-grep-cli==0.42.1 basedpyright==1.39.8

# Install global npm packages (pinned versions)
RUN npm install -g typescript-language-server@5.1.3 typescript@6.0.2

# Install go and Gopls (pinned versions)
ARG TARGETARCH
RUN curl -O -L "https://go.dev/dl/go1.23.5.linux-${TARGETARCH}.tar.gz" && \
    tar -C /usr/local -xzf go1.23.5.linux-${TARGETARCH}.tar.gz && \
    rm go1.23.5.linux-${TARGETARCH}.tar.gz && \
    /usr/local/go/bin/go install golang.org/x/tools/gopls@v0.21.1 && \
    cp ~/go/bin/gopls /usr/bin/gopls

ENV GOROOT=/usr/local/go
ENV GOPATH=/home/user/go
ENV PATH=$GOPATH/bin:$GOROOT/bin:$PATH

# Install ruby and ruby-lsp (pinned version)
RUN apt update && apt install -y ruby-full \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

RUN gem install ruby-lsp -v 0.26.9

ENV HOME=/home/user

# Download and run dotnet install script (pinned versions)
# Versions: 8.0.419, 9.0.312, 10.0.201
RUN curl -fsSL https://builds.dotnet.microsoft.com/dotnet/scripts/v1/dotnet-install.sh -o dotnet-install.sh \
    && chmod +x dotnet-install.sh \
    && ./dotnet-install.sh --channel 8.0 --install-dir /home/user/.dotnet \
    && ./dotnet-install.sh --channel 9.0 --install-dir /home/user/.dotnet \
    && ./dotnet-install.sh --channel 10.0 --install-dir /home/user/.dotnet \
    && rm dotnet-install.sh

# Add .NET to PATH
ENV PATH="${PATH}:/home/user/.dotnet"
ENV DOTNET_ROOT=/home/user/.dotnet

# Install csharp-ls globally (pinned version)
RUN dotnet tool install --global csharp-ls --version 0.22.0

# Add .NET tools to PATH
ENV PATH="${PATH}:/home/user/.dotnet/tools"


COPY Cargo.toml Cargo.lock ./

RUN mkdir src && echo "fn main() {}" > src/main.rs
RUN touch src/lib.rs
RUN cargo build --release --locked

RUN cargo install ast-grep --version 0.42.1 --locked
COPY ./src/ast_grep /usr/src/ast_grep

# Document that the container listens on port 4444
EXPOSE 4444

# Set environment variables for logging and backtrace
ENV RUST_LOG=debug,glob=info,ignore=info
ENV RUST_BACKTRACE=1
ENV RA_LOG="/tmp/rust-analyzer.log"

CMD /bin/bash -c "touch Cargo.toml && cargo build --release"
