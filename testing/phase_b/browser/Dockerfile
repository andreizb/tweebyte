FROM mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579
WORKDIR /driver
COPY frontend/package-lock.json testing/phase_b/browser/prepare.cjs ./
RUN node prepare.cjs && tar -xzf playwright-core.tgz && rm playwright-core.tgz
COPY testing/phase_b/browser/journey.cjs ./
ENTRYPOINT ["node", "/driver/journey.cjs"]
