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
# docker-cli: step 3b builds images from inside the pipeline.
# --no-install-recommends keeps the image from pulling in a desktop's worth
# of suggested packages.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv python3-pip \
      docker.io \
 && rm -rf /var/lib/apt/lists/*

USER jenkins

# Installs the plugins listed in plugins.txt at build time, so a container
# start never depends on the Jenkins update centre being reachable.
COPY plugins.txt /usr/share/jenkins/ref/plugins.txt
RUN jenkins-plugin-cli --plugin-file /usr/share/jenkins/ref/plugins.txt
