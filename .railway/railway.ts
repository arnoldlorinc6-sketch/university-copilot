import { defineRailway, github, project, service } from "railway/iac";
// This repository manages only its own resources in the environment. Other
// repositories export their own partial name.
// See https://docs.railway.com/infrastructure-as-code#multi-repo-projects
export const partial = "university-copilot";
export default defineRailway(() => {
  const universityCopilot = service("university-copilot", {
    source: github("arnoldlorinc6-sketch/university-copilot", { branch: "ui-redesign", rootDirectory: "/" }),
    build: { buildEnvironment: "V3", builder: "DOCKERFILE", dockerfilePath: "backend/Dockerfile" },
    start: "python -m backend.railway_runtime serve",
    healthcheck: "/ready",
    healthcheckTimeout: 120,
    preDeploy: [],
    replicas: { "iad": 1 },
    deploy: { preDeployTimeoutSeconds: 120, restartPolicyMaxRetries: 3 },
  });

  // CLI 5.71 supports this variable policy; SDK 3.16's ProjectDefinition
  // type omits it. A named definition retains the documented CLI policy.
  const definition = {
    variables: { managed: false },
    resources: [universityCopilot],
  };
  return project("university-copilot", definition);
});
