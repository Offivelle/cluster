// OrchardRDMAUnlock: lets Apple's RDMA-over-Thunderbolt driver start on a Thunderbolt 4 Mac.
//
// Apple's driver refuses a Thunderbolt controller whose own lane ports do not list the
// Thunderbolt 5 lane speed in their "Supported Link Speed" registry property. This
// extension adds that one bit to this Mac's own lane ports, remembers the original value,
// and asks Apple's driver to look again. It does not attach to any Apple device, sends
// nothing over the cable, and changes no hardware setting: the link keeps the speed it
// negotiated. On a Mac that already lists the bit (Thunderbolt 5) it does nothing.
//
// Written from scratch for Orchard (Apache-2.0). The idea of setting this bit was first
// published by github.com/zhaofengli/tb4-rdma-enabler; no code from it is used here.

#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOMapper.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOService.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOWorkLoop.h>
#include <libkern/version.h>
#include <string.h>

#define LOG(fmt, ...) IOLog("OrchardRDMAUnlock: " fmt "\n", ##__VA_ARGS__)

static const char *kSpeedKey = "Supported Link Speed";
static const char *kOriginalKey = "OrchardRDMAUnlock Original Link Speed";
static const UInt64 kGen4Bit = 0x2;  // 80 Gb/s lanes: what Apple's driver looks for
static const UInt64 kGen3Bit = 0x4;  // 40 Gb/s lanes: every Thunderbolt 3/4 port has it
static const UInt32 kSettleMS = 500;

// ---------------------------------------------------------------------------------------
// Second block, experimental: fixed-address memory placement on single-mapper controllers.
//
// Apple's RDMA driver places each registered memory region at an address it chose. Only the
// Thunderbolt driver's own allocator (AppleThunderboltNHIDARTVMAllocator) can do that, and
// the Thunderbolt driver installs it only on controllers with several mappers (Thunderbolt 5
// Macs). On a Thunderbolt 4 Mac each controller has one mapper with the default allocator.
// The code below reads a few private fields of that mapper object. Their positions were
// found by reading macOS 27.2 (26B123) and are valid for that build only, so every use is
// guarded by kernelBuildSupported().
class AppleThunderboltNHIDARTVMAllocator {
public:
    static OSObject *forMapper(IOMapper *mapper, unsigned int reservedPages);
};

static const char *kSupportedKernel = "xnu-13432.41.4~25";  // macOS 27.2 (26B123)
static const size_t kMapperInitFlag = 0xc9;   // IODARTMapper: 1 once the mapper is in use
static const size_t kMapperInitFlag2 = 0xca;
static const size_t kMapperAllocator = 0xf0;  // IODARTMapper: its address allocator
static const size_t kMapperLock = 0x6e8;      // IODARTMapper: IORecursiveLock *
// IODARTVMAllocator and subclasses:
static const size_t kAllocatorSpaces = 0x28;      // tree of the address ranges it has handed out
static const size_t kAllocatorLastSpace = 0x30;   // cache of the last range looked up
static const size_t kAllocatorLock = 0x38;        // IORecursiveLock *
static const size_t kAllocatorRanges = 0x48;      // IORangeAllocator *: which addresses are free
static const size_t kFixedSupported = 0x50;       // Thunderbolt allocator only: can place at a chosen address
static const size_t kFixedMinimum = 0x58;         // ... lowest such address
static const size_t kFixedMaximum = 0x60;         // ... highest such address
static const char *kDefaultAllocator = "IODARTVMAllocatorGeneric";
static const char *kThunderboltAllocator = "AppleThunderboltNHIDARTVMAllocator";

static bool kernelBuildSupported() {
    size_t want = strlen(kSupportedKernel);
    for (const char *at = version; *at; at++)
        if (strncmp(at, kSupportedKernel, want) == 0) return true;
    return false;
}
template <typename T> static T &field(void *object, size_t offset) {
    return *reinterpret_cast<T *>(static_cast<uint8_t *>(object) + offset);
}

class OrchardRDMAUnlock : public IOService {
    OSDeclareDefaultStructors(OrchardRDMAUnlock)

public:
    bool start(IOService *provider) override;
    void stop(IOService *provider) override;
    IOReturn setProperties(OSObject *properties) override;

private:
    IOWorkLoop *workLoop = nullptr;
    IOTimerEventSource *timer = nullptr;
    IONotifier *portNotifier = nullptr;
    UInt32 unlocked = 0;

    static bool portAppeared(void *target, void *ref, IOService *port, IONotifier *notifier);
    static void settled(OSObject *owner, IOTimerEventSource *sender);
    bool unlockPort(IOService *port);
    void wakeRDMADriver();
    void restorePorts();

    // Experimental block (see above).
    OSDictionary *describeMappers(bool installOnUnused);
    IOReturn installOnUnusedMapper(IOMapper *mapper);
    IOReturn upgradeMapperInUse(const char *mapperName, char *result, size_t length);
    void report(const char *command, const char *result);
};

OSDefineMetaClassAndStructors(OrchardRDMAUnlock, IOService)

static bool readNumber(IORegistryEntry *entry, const char *key, UInt64 *value, unsigned *bits) {
    OSObject *object = entry->copyProperty(key);
    OSNumber *number = OSDynamicCast(OSNumber, object);
    if (number) {
        *value = number->unsigned64BitValue();
        if (bits) *bits = number->numberOfBits();
    }
    OSSafeReleaseNULL(object);
    return number != nullptr;
}

bool OrchardRDMAUnlock::start(IOService *provider) {
    if (!IOService::start(provider)) return false;

    workLoop = IOWorkLoop::workLoop();
    timer = workLoop ? IOTimerEventSource::timerEventSource(this, &OrchardRDMAUnlock::settled) : nullptr;
    if (!timer || workLoop->addEventSource(timer) != kIOReturnSuccess) {
        LOG("could not set up, doing nothing");
        stop(provider);
        return false;
    }

    OSDictionary *ports = serviceMatching("IOThunderboltPort");
    if (ports) {
        portNotifier = addMatchingNotification(gIOPublishNotification, ports,
                                               &OrchardRDMAUnlock::portAppeared, this);
        ports->release();
    }
    if (!portNotifier) {
        LOG("could not watch for Thunderbolt ports, doing nothing");
        stop(provider);
        return false;
    }
    LOG("started");
    setProperty("Kernel Build Supported", kernelBuildSupported());
    // Report only: nothing about the mappers is changed unless a command asks for it.
    if (OSDictionary *mappers = describeMappers(false)) {
        setProperty("Mappers At Start", mappers);
        setProperty("Mappers", mappers);
        mappers->release();
    }
    registerService();
    return true;
}

void OrchardRDMAUnlock::stop(IOService *provider) {
    if (portNotifier) {
        portNotifier->remove();
        portNotifier = nullptr;
    }
    if (timer) {
        timer->cancelTimeout();
        if (workLoop) workLoop->removeEventSource(timer);
        OSSafeReleaseNULL(timer);
    }
    OSSafeReleaseNULL(workLoop);
    restorePorts();
    LOG("stopped");
    IOService::stop(provider);
}

bool OrchardRDMAUnlock::portAppeared(void *target, void *, IOService *port, IONotifier *) {
    auto *self = static_cast<OrchardRDMAUnlock *>(target);
    if (self->unlockPort(port) && self->timer) {
        // Several ports appear together at startup: wait until they have all been seen,
        // then ask Apple's driver once.
        self->timer->setTimeoutMS(kSettleMS);
    }
    return true;
}

// Adds the Thunderbolt 5 speed bit to one of this Mac's own lane ports. Returns true if
// the port was changed.
bool OrchardRDMAUnlock::unlockPort(IOService *port) {
    UInt64 speed = 0, adapter = 0, depth = ~0ULL;
    unsigned bits = 32;
    if (!readNumber(port, kSpeedKey, &speed, &bits)) return false;      // not a lane port
    if (speed & kGen4Bit) return false;                                // already Thunderbolt 5
    if (!readNumber(port, "Adapter Type", &adapter, nullptr) || adapter != 1) return false;
    IOService *router = port->getProvider();
    if (!router || !readNumber(router, "Depth", &depth, nullptr) || depth != 0) {
        return false;                                                  // a dock's port, not this Mac's
    }
    if (!(speed & kGen3Bit)) {
        LOG("port %s lists speed 0x%llx without 40 Gb/s, left alone", port->getLocation(), speed);
        return false;
    }
    if (!port->getProperty(kOriginalKey)) port->setProperty(kOriginalKey, speed, bits);
    port->setProperty(kSpeedKey, speed | kGen4Bit, bits);
    unlocked++;
    setProperty("Ports Unlocked", unlocked, 32);
    LOG("port %s: supported link speed 0x%llx -> 0x%llx", port->getLocation(), speed, speed | kGen4Bit);
    return true;
}

void OrchardRDMAUnlock::settled(OSObject *owner, IOTimerEventSource *) {
    static_cast<OrchardRDMAUnlock *>(owner)->wakeRDMADriver();
}

// Apple's RDMA driver attaches to each IOThunderboltLocalNode. If it looked before the bit
// was set it gave up; registering the node again makes the system offer it once more.
// Nodes where it is already running are left alone.
void OrchardRDMAUnlock::wakeRDMADriver() {
    OSDictionary *nodes = serviceMatching("IOThunderboltLocalNode");
    OSIterator *iterator = nodes ? getMatchingServices(nodes) : nullptr;
    OSSafeReleaseNULL(nodes);
    if (!iterator) {
        LOG("no Thunderbolt local node found");
        return;
    }
    UInt32 asked = 0, running = 0;
    while (OSObject *object = iterator->getNextObject()) {
        IOService *node = OSDynamicCast(IOService, object);
        if (!node) continue;
        bool hasRDMA = false;
        if (OSIterator *clients = node->getClientIterator()) {
            while (OSObject *client = clients->getNextObject()) {
                if (client->metaCast("AppleThunderboltRDMAPort")) hasRDMA = true;
            }
            clients->release();
        }
        if (hasRDMA) {
            running++;
        } else {
            node->registerService(kIOServiceAsynchronous);
            asked++;
        }
    }
    iterator->release();
    setProperty("Local Nodes Asked", asked, 32);
    LOG("asked Apple's RDMA driver to look again on %u controller(s); already running on %u", asked, running);
}

void OrchardRDMAUnlock::restorePorts() {
    OSDictionary *ports = serviceMatching("IOThunderboltPort");
    OSIterator *iterator = ports ? getMatchingServices(ports) : nullptr;
    OSSafeReleaseNULL(ports);
    if (!iterator) return;
    while (OSObject *object = iterator->getNextObject()) {
        IOService *port = OSDynamicCast(IOService, object);
        UInt64 original = 0;
        unsigned bits = 32;
        if (port && readNumber(port, kOriginalKey, &original, &bits)) {
            port->setProperty(kSpeedKey, original, bits);
            port->removeProperty(kOriginalKey);
            LOG("port %s: supported link speed put back to 0x%llx", port->getLocation(), original);
        }
    }
    iterator->release();
}

// ---------------------------------------------------------------------------------------
// Experimental block: Thunderbolt mappers.

static bool isThunderboltMapper(IOService *mapper, char *name, size_t length) {
    IOService *nub = mapper->getProvider();
    if (!nub || strncmp(nub->getName(), "mapper-acio", 11) != 0) return false;
    strlcpy(name, nub->getName(), length);
    return true;
}

// The same two calls Apple's Thunderbolt driver makes on multi-mapper controllers. macOS
// itself refuses (and changes nothing) if the mapper has already been used.
IOReturn OrchardRDMAUnlock::installOnUnusedMapper(IOMapper *mapper) {
    OSObject *allocator = AppleThunderboltNHIDARTVMAllocator::forMapper(mapper, 0);
    if (!allocator) return kIOReturnNoMemory;
    IOReturn result = mapper->callPlatformFunction("setAllocator", true, allocator, nullptr, nullptr, nullptr);
    allocator->release();
    return result;
}

// One line per Thunderbolt mapper: whether it is already in use and which allocator it has.
// With installOnUnused, a mapper that nothing has used yet gets the fixed-address allocator.
OSDictionary *OrchardRDMAUnlock::describeMappers(bool installOnUnused) {
    OSDictionary *out = OSDictionary::withCapacity(4);
    OSDictionary *matching = serviceMatching("IODARTMapper");
    OSIterator *iterator = matching ? getMatchingServices(matching) : nullptr;
    OSSafeReleaseNULL(matching);
    if (!out || !iterator) {
        OSSafeReleaseNULL(iterator);
        return out;
    }
    bool supported = kernelBuildSupported();
    while (OSObject *object = iterator->getNextObject()) {
        IOMapper *mapper = OSDynamicCast(IOMapper, object);
        char name[48], line[200];
        if (!mapper || !isThunderboltMapper(mapper, name, sizeof name)) continue;
        if (!supported) {
            snprintf(line, sizeof line, "not examined: this macOS build is not supported");
        } else {
            uint8_t used = field<uint8_t>(mapper, kMapperInitFlag), used2 = field<uint8_t>(mapper, kMapperInitFlag2);
            OSObject *allocator = field<OSObject *>(mapper, kMapperAllocator);
            bool unused = !(used & 1) && !(used2 & 1) && !allocator;
            const char *kind = allocator ? allocator->getMetaClass()->getClassName() : "none";
            int n = snprintf(line, sizeof line, "in use=%d (flags %02x %02x) allocator=%s lock=%d retain=%d", !unused,
                             used, used2, kind, field<void *>(mapper, kMapperLock) != nullptr, mapper->getRetainCount());
            if (unused && installOnUnused) {
                IOReturn result = installOnUnusedMapper(mapper);
                OSObject *now = field<OSObject *>(mapper, kMapperAllocator);
                snprintf(line + n, sizeof line - (size_t)n, " -> install on unused mapper: 0x%x, allocator now %s", result,
                         now ? now->getMetaClass()->getClassName() : "none");
            }
        }
        LOG("%s: %s", name, line);
        if (OSString *text = OSString::withCString(line)) {
            out->setObject(name, text);
            text->release();
        }
    }
    iterator->release();
    return out;
}

// For a mapper that is already in use. macOS will not swap its allocator, so this gives the
// mapper a Thunderbolt allocator that takes over the default allocator's records: the tree of
// ranges handed out and the free-address list move across unchanged, so every existing
// mapping is still tracked by the structures that created it. The Thunderbolt allocator
// treats ordinary requests exactly as the default one does (it is a subclass and calls the
// same code) and can also place a region at a chosen address. The old allocator object is
// left alive, empty, in case another thread still holds its address.
IOReturn OrchardRDMAUnlock::upgradeMapperInUse(const char *mapperName, char *result, size_t length) {
    if (!kernelBuildSupported()) {
        snprintf(result, length, "refused: this macOS build is not supported");
        return kIOReturnUnsupported;
    }
    IOMapper *mapper = nullptr;
    OSDictionary *matching = serviceMatching("IODARTMapper");
    OSIterator *iterator = matching ? getMatchingServices(matching) : nullptr;
    OSSafeReleaseNULL(matching);
    while (OSObject *object = iterator ? iterator->getNextObject() : nullptr) {
        IOMapper *candidate = OSDynamicCast(IOMapper, object);
        char name[48];
        if (candidate && isThunderboltMapper(candidate, name, sizeof name) && strncmp(name, mapperName, sizeof name) == 0) {
            mapper = candidate;
            mapper->retain();
            break;
        }
    }
    OSSafeReleaseNULL(iterator);
    if (!mapper) {
        snprintf(result, length, "refused: no Thunderbolt mapper named %s", mapperName);
        return kIOReturnNotFound;
    }

    IOReturn status = kIOReturnError;
    IORecursiveLock *mapperLock = field<IORecursiveLock *>(mapper, kMapperLock);
    OSObject *fresh = nullptr;
    if (!mapperLock) {
        snprintf(result, length, "refused: the mapper has no lock where one is expected");
    } else if (!(fresh = AppleThunderboltNHIDARTVMAllocator::forMapper(mapper, 0))) {
        snprintf(result, length, "failed: could not create the Thunderbolt allocator");
    } else if (strncmp(fresh->getMetaClass()->getClassName(), kThunderboltAllocator, 64) != 0) {
        snprintf(result, length, "refused: unexpected new allocator class %s", fresh->getMetaClass()->getClassName());
    } else if (!(field<uint8_t>(fresh, kFixedSupported) & 1)) {
        snprintf(result, length, "refused: this controller's mapper does not support placing at a chosen address");
    } else if (field<void *>(fresh, kAllocatorSpaces) || !field<void *>(fresh, kAllocatorRanges) ||
               !field<void *>(fresh, kAllocatorLock)) {
        snprintf(result, length, "refused: the new allocator does not look as expected");
    } else {
        unsigned long long lowest = field<uint64_t>(fresh, kFixedMinimum), highest = field<uint64_t>(fresh, kFixedMaximum);
        IORecursiveLockLock(mapperLock);
        OSObject *current = field<OSObject *>(mapper, kMapperAllocator);
        const char *kind = current ? current->getMetaClass()->getClassName() : "none";
        if (!(field<uint8_t>(mapper, kMapperInitFlag) & 1) || !current) {
            snprintf(result, length, "refused: the mapper is not in use yet (use the unused-mapper install)");
        } else if (strncmp(kind, kThunderboltAllocator, 64) == 0) {
            snprintf(result, length, "nothing to do: the mapper already has the Thunderbolt allocator");
            status = kIOReturnSuccess;
        } else if (strncmp(kind, kDefaultAllocator, 64) != 0) {
            snprintf(result, length, "refused: the mapper's allocator is %s, not the default one", kind);
        } else if (!field<void *>(current, kAllocatorRanges) || !field<void *>(current, kAllocatorLock)) {
            snprintf(result, length, "refused: the mapper's allocator does not look as expected");
        } else {
            IORecursiveLock *currentLock = field<IORecursiveLock *>(current, kAllocatorLock);
            IORecursiveLock *freshLock = field<IORecursiveLock *>(fresh, kAllocatorLock);
            IORecursiveLockLock(currentLock);
            IORecursiveLockLock(freshLock);
            const size_t moving[] = {kAllocatorSpaces, kAllocatorLastSpace, kAllocatorRanges};
            for (size_t offset : moving) {
                void *moved = field<void *>(current, offset);
                field<void *>(current, offset) = field<void *>(fresh, offset);
                field<void *>(fresh, offset) = moved;
            }
            field<OSObject *>(mapper, kMapperAllocator) = fresh;  // keeps the reference forMapper returned
            IORecursiveLockUnlock(freshLock);
            IORecursiveLockUnlock(currentLock);
            fresh = nullptr;  // now owned by the mapper; the old allocator is deliberately not released
            snprintf(result, length, "done: %s now has the Thunderbolt allocator; chosen addresses 0x%llx to 0x%llx",
                     mapperName, lowest, highest);
            status = kIOReturnSuccess;
        }
        IORecursiveLockUnlock(mapperLock);
    }
    OSSafeReleaseNULL(fresh);
    mapper->release();
    return status;
}

void OrchardRDMAUnlock::report(const char *command, const char *result) {
    setProperty("Last Command", command);
    setProperty("Last Result", result);
    LOG("command \"%s\": %s", command, result);
}

// Commands from spikes/rdma_helper_cmd, accepted from the root user only. The mutating
// commands change kernel memory structures, so an admin-group account is not enough; the
// caller must be root (run the tool with sudo).
IOReturn OrchardRDMAUnlock::setProperties(OSObject *properties) {
    OSDictionary *dictionary = OSDynamicCast(OSDictionary, properties);
    OSString *command = dictionary ? OSDynamicCast(OSString, dictionary->getObject("OrchardCommand")) : nullptr;
    if (!command) return kIOReturnBadArgument;
    if (IOUserClient::clientHasPrivilege(current_task(), kIOClientPrivilegeAdministrator) != kIOReturnSuccess)
        return kIOReturnNotPrivileged;

    if (command->isEqualTo("status")) {
        if (OSDictionary *mappers = describeMappers(false)) {
            setProperty("Mappers", mappers);
            mappers->release();
        }
        report("status", "ok");
        return kIOReturnSuccess;
    }
    static const char upgrade[] = "upgrade ";  // e.g. "upgrade mapper-acio1"
    const char *text = command->getCStringNoCopy();
    if (strncmp(text, "install-unused", 15) == 0) {
        if (OSDictionary *mappers = describeMappers(true)) {
            setProperty("Mappers", mappers);
            mappers->release();
        }
        report(text, "ok: see Mappers");
        return kIOReturnSuccess;
    }
    if (strncmp(text, upgrade, sizeof upgrade - 1) == 0) {
        char result[200];
        IOReturn status = upgradeMapperInUse(text + sizeof upgrade - 1, result, sizeof result);
        report(text, result);
        if (OSDictionary *mappers = describeMappers(false)) {
            setProperty("Mappers", mappers);
            mappers->release();
        }
        return status;
    }
    report(text, "unknown command");
    return kIOReturnUnsupported;
}
