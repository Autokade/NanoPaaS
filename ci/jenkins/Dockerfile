# Jenkins LTS, plus the tools our pipeline shells out to.
#
# Why a custom image rather than the stock one: a Jenkins you configured by
# clicking in the UI cannot be committed, reviewed, or rebuilt. Everything
# here is in git, so `docker compose up` on a fresh machine gives an
# identical controller.
FROM jenkins/jenkins:lts-jdk21

# Skip the "unlock Jenkins with this password from the logs" wizard.
# Configuration comes from jcasc.yaml instead.
ENV JAVA_OPTS="-Djenkins.install.runSetupWizard=false"
ENV CASC_JENKINS_CONFIG=/var/jenkins_conf/jcasc.yaml

USER root

# python3 + venv: the pipeline runs nanopaas's own test suite.
# --no-install-recommends keeps the image from pulling in a desktop's worth
# of suggested packages.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv python3-pip \
      curl ca-certificates git \
 && rm -rf /var/lib/apt/lists/*

# The Docker CLI, from Docker's official static build.
#
# Not the distro's docker.io package: that installs the daemon too, which we
# never run - this container talks to the HOST daemon over the mounted
# socket. A pinned static binary is also reproducible, where a distro
# package silently changes name and contents between releases.
ARG DOCKER_CLI_VERSION=27.3.1
RUN curl -fsSL "https://download.docker.com/linux/static/stable/x86_64/docker-${DOCKER_CLI_VERSION}.tgz" \
      -o /tmp/docker.tgz \
 && tar -xzf /tmp/docker.tgz -C /tmp --strip-components=1 docker/docker \
 && install -m 0755 /tmp/docker /usr/local/bin/docker \
 && rm -f /tmp/docker.tgz /tmp/docker \
 && docker --version

# Trivy, for the image scan stage. Installed from its own apt repo because
# Debian does not package it. The key is fetched once and stored, so the
# install is not trusting whatever the mirror serves at build time.
RUN install -m 0755 -d /etc/apt/keyrings \
 && curl -fsSL https://aquasecurity.github.io/trivy-repo/deb/public.key \
      -o /etc/apt/keyrings/trivy.asc \
 && echo "deb [signed-by=/etc/apt/keyrings/trivy.asc] https://aquasecurity.github.io/trivy-repo/deb generic main" \
      > /etc/apt/sources.list.d/trivy.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends trivy \
 && rm -rf /var/lib/apt/lists/*

USER jenkins

# Installs the plugins listed in plugins.txt at build time, so a container
# start never depends on the Jenkins update centre being reachable.
COPY plugins.txt /usr/share/jenkins/ref/plugins.txt
RUN jenkins-plugin-cli --plugin-file /usr/share/jenkins/ref/plugins.txt
