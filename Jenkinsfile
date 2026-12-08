// CI for the nanopaas platform itself.
//
// Step 3b adds a second pipeline that builds and deploys *applications*.
// This one answers a narrower question: is the platform's own code sound?

pipeline {
    // Run anywhere available. Single-machine setup, so that means the
    // controller. A shared Jenkins would name a labelled agent here.
    agent any

    options {
        // Prefix every console line with a time. Without this you cannot
        // tell a slow stage from a hung one.
        timestamps()

        // Keep 20 builds. Unbounded history is how Jenkins volumes quietly
        // fill a disk.
        buildDiscarder(logRotator(numToKeepStr: '20'))

        // A hard ceiling, so a wedged build cannot occupy an executor forever.
        timeout(time: 15, unit: 'MINUTES')
    }

    environment {
        // Keeps pip from writing .pyc files and from phoning home about
        // new versions on every run.
        PIP_DISABLE_PIP_VERSION_CHECK = '1'
        PYTHONDONTWRITEBYTECODE = '1'
    }

    stages {
        stage('Checkout') {
            steps {
                // Clones /srv/nanopaas (the bind-mounted project) using the
                // SCM settings that jcasc.yaml defined for this job.
                checkout scm

                // Record exactly which commit this build tested. Printing it
                // is cheap and saves an argument later.
                sh 'git log -1 --format="building %h %s"'
            }
        }

        stage('Environment') {
            steps {
                // A venv per build: the controller's Python is never mutated,
                // and a dependency change cannot leak between builds.
                sh '''
                    python3 -m venv .venv
                    . .venv/bin/activate
                    python -m pip install -q -r requirements-dev.txt
                '''
            }
        }

        stage('Checks') {
            // Both run against the same workspace. Safe here because neither
            // writes to the source tree - only to reports/. If a check ever
            // starts mutating files, give it its own workspace instead.
            parallel {
                stage('Tests') {
                    steps {
                        sh '''
                            . .venv/bin/activate
                            mkdir -p reports
                            python -m pytest tests/ -q \
                                --junitxml=reports/junit.xml
                        '''
                    }
                }

                stage('Syntax') {
                    steps {
                        // compileall parses every module. Catches a syntax
                        // error in a file no test happens to import.
                        sh '''
                            . .venv/bin/activate
                            python -m compileall -q nanopaas
                        '''
                    }
                }
            }
        }

        stage('Hook smoke test') {
            steps {
                // Proves the thing the unit tests cannot: that a real
                // `git push` into a real bare repo triggers the hook.
                // Runs against a throwaway NANOPAAS_ROOT so it cannot
                // disturb anything on the host.
                sh '''
                    set -e
                    export NANOPAAS_ROOT="$WORKSPACE/.ci-paas"
                    rm -rf "$NANOPAAS_ROOT" "$WORKSPACE/.ci-app"

                    python3 -m nanopaas init smoke

                    mkdir -p "$WORKSPACE/.ci-app"
                    cp -r examples/hello-app/* "$WORKSPACE/.ci-app/"
                    cd "$WORKSPACE/.ci-app"

                    git init -q -b main
                    git -c user.email=ci@local -c user.name=ci add -A
                    git -c user.email=ci@local -c user.name=ci commit -qm smoke
                    git remote add paas "$NANOPAAS_ROOT/repos/smoke.git"

                    # The push must report a prepared release. grep -q exits
                    # non-zero if the line is absent, failing the stage.
                    git push paas main 2>&1 | tee push.log
                    grep -q "release prepared" push.log
                '''
            }
        }
    }

    post {
        always {
            // Turns pytest's XML into Jenkins' test trend graph.
            // allowEmptyResults stops a failure *before* the test stage
            // from being reported as "no tests" instead of its real cause.
            junit allowEmptyResults: true, testResults: 'reports/junit.xml'
        }
        success {
            echo 'nanopaas CI passed'
        }
        failure {
            echo 'nanopaas CI failed - check the first failing stage above'
        }
        cleanup {
            // Runs whatever happened. A stale workspace is how a build
            // passes on files the commit does not actually contain.
            cleanWs()
        }
    }
}
