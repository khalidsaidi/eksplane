# The lab needs a current NFS-Ganesha: releases before Debian sid's fail NFS 4.1
# attribute reads from Linux 7.0 clients with a remote I/O error.
FROM debian:sid@sha256:06889db0e48042b40d026b4505858812e4cb29f5cf7822189bb5be6522b4bee0
RUN apt-get update && apt-get install -y --no-install-recommends nfs-ganesha nfs-ganesha-vfs rpcbind \
    && rm -rf /var/lib/apt/lists/* && mkdir -p /run/ganesha /export /var/lib/nfs/ganesha
COPY ganesha.conf /etc/ganesha/ganesha.conf
CMD ["/bin/sh", "-c", "rpcbind -w && exec /usr/bin/ganesha.nfsd -F -L /dev/stdout -f /etc/ganesha/ganesha.conf"]
