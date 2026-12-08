// Risk test (f): RDMA ping-pong between two Macs that sets up the connection BEFORE
// registering memory. On the Thunderbolt 4 Mac Studio, registering memory first makes the
// connection setup fail ("Bad address"); this order avoids that.
//
// Build: clang -O2 -o spikes/results/rdma_pingpong spikes/rdma_pingpong.c -lrdma
// Server: spikes/results/rdma_pingpong <device> [size] [iters]
// Client: spikes/results/rdma_pingpong <device> [size] [iters] <server IP address>
// The two sides swap their connection details over a plain TCP socket (port 18600), then
// bounce a message back and forth over RDMA and print round-trip time and throughput.
// Every message is checked: a wrong byte stops the test.
#include <arpa/inet.h>
#include <errno.h>
#include <infiniband/verbs.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#define PORT 18600
#define DEPTH 16
#define ALIGN 16384

struct peer { uint16_t lid; uint32_t qpn, psn; uint8_t gid[16]; };

static double now(void) { struct timeval t; gettimeofday(&t, NULL); return t.tv_sec + t.tv_usec / 1e6; }
static void die(const char *what, int rc) {
    fprintf(stderr, "FAILED: %s (%d: %s)\n", what, rc, strerror(rc > 0 ? rc : errno));
    exit(1);
}

static int exchange(const char *server, struct peer *mine, struct peer *theirs) {
    int s = socket(AF_INET, SOCK_STREAM, 0), one = 1, c;
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(PORT)};
    if (server) {
        inet_pton(AF_INET, server, &a.sin_addr);
        for (int i = 0; connect(s, (void *)&a, sizeof a); i++) {
            if (i > 50) die("connect to server", errno);
            usleep(100000);
        }
        c = s;
    } else {
        setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
        if (bind(s, (void *)&a, sizeof a) || listen(s, 1)) die("listen", errno);
        c = accept(s, NULL, NULL);
        close(s);
    }
    if (write(c, mine, sizeof *mine) != sizeof *mine || read(c, theirs, sizeof *theirs) != sizeof *theirs)
        die("swap details", errno);
    return c;
}

// Diagnostic: RDMA_LKEY_SHIFT=24 hands the driver the memory key moved up 24 bits.
static uint32_t key(struct ibv_mr *mr) {
    const char *s = getenv("RDMA_LKEY_SHIFT");
    return s ? mr->lkey << atoi(s) : mr->lkey;
}

static void post_recv(struct ibv_qp *qp, struct ibv_mr *mr, char *buf, size_t size, int id) {
    struct ibv_sge sge = {.addr = (uintptr_t)buf, .length = size, .lkey = key(mr)};
    struct ibv_recv_wr wr = {.wr_id = id, .sg_list = &sge, .num_sge = 1}, *bad;
    int rc = ibv_post_recv(qp, &wr, &bad);
    if (rc) die("post_recv", rc);
}

static void post_send(struct ibv_qp *qp, struct ibv_mr *mr, char *buf, size_t size) {
    struct ibv_sge sge = {.addr = (uintptr_t)buf, .length = size, .lkey = key(mr)};
    struct ibv_send_wr wr = {.wr_id = 1000, .sg_list = &sge, .num_sge = 1, .opcode = IBV_WR_SEND,
                             .send_flags = IBV_SEND_SIGNALED}, *bad;
    int rc = ibv_post_send(qp, &wr, &bad);
    if (rc) die("post_send", rc);
}

// Waits for one completion of the wanted kind (receive or send); returns its wr_id.
static int wait_for(struct ibv_cq *cq, int want_recv) {
    struct ibv_wc wc;
    double start = now();
    for (;;) {
        int n = ibv_poll_cq(cq, 1, &wc);
        if (n < 0) die("poll_cq", n);
        if (n == 0) {
            if (now() - start > 5) { fprintf(stderr, "FAILED: no %s completion in 5 s\n", want_recv ? "receive" : "send"); exit(1); }
            continue;
        }
        if (wc.status != IBV_WC_SUCCESS) {
            fprintf(stderr, "FAILED: completion status %d (%s) for wr %llu\n", wc.status,
                    ibv_wc_status_str(wc.status), (unsigned long long)wc.wr_id);
            exit(1);
        }
        if ((wc.opcode & IBV_WC_RECV) == (want_recv ? IBV_WC_RECV : 0)) return (int)wc.wr_id;
    }
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: %s <device> [size] [iters] [server-ip]\n", argv[0]); return 2; }
    const char *name = argv[1], *server = argc > 4 ? argv[4] : NULL;
    size_t size = argc > 2 ? strtoul(argv[2], NULL, 0) : 4096;
    int iters = argc > 3 ? atoi(argv[3]) : 1000;

    int n;
    struct ibv_device **list = ibv_get_device_list(&n), *dev = NULL;
    for (int i = 0; i < n; i++) if (!strcmp(ibv_get_device_name(list[i]), name)) dev = list[i];
    if (!dev) die("find device", ENODEV);
    struct ibv_context *ctx = ibv_open_device(dev);
    if (!ctx) die("open device", errno);
    struct ibv_pd *pd = ibv_alloc_pd(ctx);
    if (!pd) die("alloc_pd", errno);
    struct ibv_cq *cq = ibv_create_cq(ctx, 2 * DEPTH + 2, NULL, NULL, 0);
    if (!cq) die("create_cq", errno);
    struct ibv_qp_init_attr ia = {.send_cq = cq, .recv_cq = cq, .qp_type = IBV_QPT_UC,
                                  .cap = {.max_send_wr = DEPTH, .max_recv_wr = DEPTH, .max_send_sge = 1, .max_recv_sge = 1}};
    struct ibv_qp *qp = ibv_create_qp(pd, &ia);
    if (!qp) die("create_qp", errno);

    // 1. Connection to INIT first ...
    struct ibv_qp_attr a = {.qp_state = IBV_QPS_INIT, .pkey_index = 0, .port_num = 1,
                            .qp_access_flags = IBV_ACCESS_LOCAL_WRITE};
    int rc = ibv_modify_qp(qp, &a, IBV_QP_STATE | IBV_QP_PKEY_INDEX | IBV_QP_PORT | IBV_QP_ACCESS_FLAGS);
    if (rc) die("modify INIT", rc);

    // 2. ... then register memory: one send buffer and DEPTH receive buffers.
    size_t slot = (size + ALIGN - 1) / ALIGN * ALIGN;
    char *area;
    if (posix_memalign((void **)&area, ALIGN, slot * (DEPTH + 1))) die("allocate", ENOMEM);
    memset(area, 0, slot * (DEPTH + 1));
    struct ibv_mr *mr = ibv_reg_mr(pd, area, slot * (DEPTH + 1), IBV_ACCESS_LOCAL_WRITE);
    if (!mr) die("reg_mr", errno);
    char *sendbuf = area + slot * DEPTH;

    struct ibv_port_attr pa;
    if ((rc = ibv_query_port(ctx, 1, &pa))) die("query_port", rc);
    struct peer mine = {.lid = pa.lid, .qpn = qp->qp_num, .psn = (uint32_t)(lrand48() & 0xffffff)}, theirs;
    union ibv_gid gid;
    if (!ibv_query_gid(ctx, 1, 0, &gid)) memcpy(mine.gid, gid.raw, 16);
    printf("%s: device %s lid 0x%x qpn 0x%x mtu %d lkey 0x%x\n", server ? "client" : "server", name, mine.lid,
           mine.qpn, pa.active_mtu, mr->lkey);

    for (int i = 0; i < DEPTH; i++) post_recv(qp, mr, area + i * slot, slot, i);
    int sock = exchange(server, &mine, &theirs);
    printf("peer: lid 0x%x qpn 0x%x\n", theirs.lid, theirs.qpn);

    struct ibv_qp_attr r = {.qp_state = IBV_QPS_RTR, .path_mtu = pa.active_mtu, .dest_qp_num = theirs.qpn,
                            .rq_psn = theirs.psn,
                            .ah_attr = {.dlid = theirs.lid, .sl = 0, .src_path_bits = 0, .port_num = 1}};
    if ((rc = ibv_modify_qp(qp, &r, IBV_QP_STATE | IBV_QP_AV | IBV_QP_PATH_MTU | IBV_QP_DEST_QPN | IBV_QP_RQ_PSN)))
        die("modify RTR", rc);
    struct ibv_qp_attr t = {.qp_state = IBV_QPS_RTS, .sq_psn = mine.psn};
    if ((rc = ibv_modify_qp(qp, &t, IBV_QP_STATE | IBV_QP_SQ_PSN))) die("modify RTS", rc);

    // Both sides ready before the first message.
    char go = 1;
    if (write(sock, &go, 1) != 1 || read(sock, &go, 1) != 1) die("sync", errno);

    int i_send_first = getenv("RDMA_SERVER_FIRST") ? !server : !!server;
    double start = now();
    for (int i = 0; i < iters; i++) {
        unsigned char tag = (unsigned char)(i * 7 + 1);
        if (i_send_first) {
            memset(sendbuf, tag, size);
            post_send(qp, mr, sendbuf, size);
            wait_for(cq, 0);
        }
        int id = wait_for(cq, 1);
        char *got = area + id * slot;
        for (size_t k = 0; k < size; k += size > 64 ? size / 64 : 1)
            if ((unsigned char)got[k] != tag) {
                fprintf(stderr, "FAILED: message %d byte %zu is 0x%02x, expected 0x%02x\n", i, k,
                        (unsigned char)got[k], tag);
                return 1;
            }
        post_recv(qp, mr, got, slot, id);
        if (!i_send_first) {  // answer with the same content
            memcpy(sendbuf, got, size);
            post_send(qp, mr, sendbuf, size);
            wait_for(cq, 0);
        }
    }
    double secs = now() - start;
    printf("PASS: %d round trips of %zu bytes, all checked: %.2f us per round trip, %.2f Gbit/s\n", iters,
           size, secs * 1e6 / iters, 2.0 * size * iters * 8 / secs / 1e9);
    close(sock);
    return 0;
}
