// 实验二加分项：与 GitHub Actions 做同一流水线的对照实现
// 学号 SX2524024  姓名 房楠楠
//
// 做两套实现的目的不是重复劳动，而是对比两种 CI 模型的差异：
//   - GitHub Actions：声明式、托管、matrix 是一等公民、artifact 自动管理
//   - Jenkins：脚本式（Groovy）、自托管、并行需手写 parallel、需自己管工作区清理
// 具体对比见实验报告 4.6 节。

pipeline {
    agent any

    environment {
        STUDENT_ID   = 'SX2524024'
        STUDENT_NAME = 'FangNannan'
        // Jenkins 默认不清理工作区，必须显式处理，否则上次运行的
        // .venv 和 reports 会污染本次结果——这是 Jenkins 与
        // GitHub Actions（每次全新容器）最容易踩的差异之一
        VENV = '.venv-ci'
    }

    options {
        timeout(time: 20, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '20'))
        timestamps()
    }

    triggers {
        pollSCM('H/5 * * * *')   // 每 5 分钟轮询代码变更
    }

    stages {
        stage('准备') {
            steps {
                echo "软件测试综合实验 2026 | 学号 ${env.STUDENT_ID} | 姓名 房楠楠"
                echo "构建号 #${env.BUILD_NUMBER} | 提交 ${env.GIT_COMMIT}"
                // 显式清理，对应 GitHub Actions 的"每次全新 runner"
                sh 'rm -rf ${VENV} reports dist build'
                sh 'python3 -m venv ${VENV}'
                sh '${VENV}/bin/pip install --upgrade pip'
                sh '${VENV}/bin/pip install -e ".[dev]" build'
            }
        }

        stage('静态检查') {
            steps {
                sh '${VENV}/bin/ruff check src tests'
            }
        }

        stage('单元测试') {
            steps {
                // 即使测试失败也继续走到 post 段以便收集报告，
                // 因此这里不让 shell 的非零退出直接中断流水线
                sh '''
                    ${VENV}/bin/pytest -m "not live" \
                        --junitxml=reports/junit.xml \
                        --cov=scholarprobe \
                        --cov-report=xml:reports/coverage.xml \
                        --cov-report=html:reports/htmlcov \
                        -v
                '''
            }
            post {
                always {
                    // Jenkins 的 junit 步骤会解析 XML 并生成趋势图，
                    // 这是它相对 GitHub Actions 的一个优势：
                    // 历史失败趋势开箱即用，无需额外 action
                    junit allowEmptyResults: true, testResults: 'reports/junit.xml'
                }
            }
        }

        stage('构建打包') {
            steps {
                sh '${VENV}/bin/python -m build'
                sh 'ls -lh dist/'
            }
        }

        stage('打包产物冒烟测试') {
            steps {
                sh '''
                    rm -rf /tmp/clean-jenkins
                    python3 -m venv /tmp/clean-jenkins
                    /tmp/clean-jenkins/bin/pip install --upgrade pip
                    /tmp/clean-jenkins/bin/pip install dist/*.whl
                    /tmp/clean-jenkins/bin/scholarprobe --version
                    /tmp/clean-jenkins/bin/scholarprobe --selftest
                '''
            }
        }
    }

    post {
        always {
            // archiveArtifacts 是 Jenkins 核心步骤，无需插件。
            // 覆盖率 HTML 报告随 reports/** 一并归档，可从构建页面下载。
            archiveArtifacts artifacts: 'dist/*, reports/**',
                             allowEmptyArchive: true,
                             fingerprint: true

            // 这里原先调用了 publishHTML（HTML Publisher 插件提供），
            // 用于把覆盖率报告挂成 Jenkins 页面上的一个入口。
            // 实测该插件未随建议插件集安装，导致 Groovy 无法解析该方法名，
            // 抛 NoSuchMethodError：五个 stage 全部成功后仍以 FAILURE 收尾。
            // 这是一个典型的"CI 配置引用了未安装插件"问题——报错发生在
            // post 块而非任何 stage 内，因此表面上看"一切正常但最后失败"。
            // 覆盖率数据已由上面的 archiveArtifacts 归档，报告所需的
            // 测试结果页面由 junit 步骤提供（Jenkins 核心功能），
            // 故直接移除该步骤而非引入额外插件依赖。
        }
        success {
            echo "流水线通过 | 学号 ${env.STUDENT_ID}"
        }
        failure {
            echo "流水线失败，请查阅上方 junit 报告 | 学号 ${env.STUDENT_ID}"
        }
        cleanup {
            sh 'rm -rf ${VENV} /tmp/clean-jenkins || true'
        }
    }
}
