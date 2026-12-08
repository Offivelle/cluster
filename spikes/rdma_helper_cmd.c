// Sends one command to the OrchardRDMAUnlock helper extension and prints what it reports.
// Build: clang -O1 -o spikes/results/rdma_helper_cmd spikes/rdma_helper_cmd.c -framework IOKit -framework CoreFoundation
// Usage: spikes/results/rdma_helper_cmd                 show the helper's report
//        spikes/results/rdma_helper_cmd "<command>"     send a command, then show the report
// Commands are handled by the helper (rdma-unlock/kext/OrchardRDMAUnlock.cpp); it accepts them
// only from an administrator account.
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <stdio.h>

static void show(const void *key, const void *value, void *indent) {
    char k[256], v[2048];
    if (!CFStringGetCString(key, k, sizeof k, kCFStringEncodingUTF8)) return;
    if (CFGetTypeID(value) == CFDictionaryGetTypeID()) {
        printf("%s%s:\n", (const char *)indent, k);
        CFDictionaryApplyFunction(value, show, "    ");
        return;
    }
    CFStringRef text = CFGetTypeID(value) == CFStringGetTypeID() ? CFRetain(value)
                                                                 : CFCopyDescription(value);
    if (CFGetTypeID(value) == CFNumberGetTypeID()) {
        long long n = 0;
        CFNumberGetValue(value, kCFNumberLongLongType, &n);
        snprintf(v, sizeof v, "%lld", n);
    } else if (!CFStringGetCString(text, v, sizeof v, kCFStringEncodingUTF8)) {
        snprintf(v, sizeof v, "?");
    }
    CFRelease(text);
    printf("%s%s = %s\n", (const char *)indent, k, v);
}

int main(int argc, char **argv) {
    io_service_t helper = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("OrchardRDMAUnlock"));
    if (!helper) { fprintf(stderr, "The helper extension is not loaded on this Mac.\n"); return 1; }
    if (argc > 1) {
        CFStringRef command = CFStringCreateWithCString(NULL, argv[1], kCFStringEncodingUTF8);
        kern_return_t rc = IORegistryEntrySetCFProperty(helper, CFSTR("OrchardCommand"), command);
        printf("command \"%s\": %s (0x%x)\n", argv[1], rc == KERN_SUCCESS ? "accepted" : "REFUSED", rc);
    }
    CFMutableDictionaryRef props = NULL;
    if (IORegistryEntryCreateCFProperties(helper, &props, NULL, 0) == KERN_SUCCESS && props) {
        const char *keys[] = {"Ports Unlocked", "Local Nodes Asked", "Kernel Build Supported", "Last Command",
                              "Last Result", "Mappers At Start", "Mappers"};
        for (unsigned i = 0; i < sizeof keys / sizeof *keys; i++) {
            CFStringRef k = CFStringCreateWithCString(NULL, keys[i], kCFStringEncodingUTF8);
            const void *v = CFDictionaryGetValue(props, k);
            if (v) show(k, v, "");
            CFRelease(k);
        }
    }
    return 0;
}
