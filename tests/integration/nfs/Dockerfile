FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends nfs-ganesha nfs-ganesha-vfs rpcbind \
    && rm -rf /var/lib/apt/lists/* && mkdir -p /run/ganesha /export /var/lib/nfs/ganesha
COPY ganesha.conf /etc/ganesha/ganesha.conf
CMD ["/bin/sh", "-c", "rpcbind -w && exec /usr/bin/ganesha.nfsd -F -L /dev/stdout -f /etc/ganesha/ganesha.conf"]
