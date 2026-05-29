# Centaur overlay image.
#
# The Helm chart mounts the contents of `sourcePath` (/overlay) into both the
# API pod (/app/overlay/org) and the sandbox pods (/home/agent/overlay/org).
# This image only needs to carry the overlay tree — no runtime is executed from
# it, so a minimal base keeps it small.
FROM alpine:3.20

WORKDIR /overlay
COPY . /overlay

# Drop VCS metadata if it slips past .dockerignore.
RUN rm -rf /overlay/.git
