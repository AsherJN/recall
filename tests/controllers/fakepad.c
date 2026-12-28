/* A simulated game controller, for tests/controllers/simulated.py.
 *
 * It stands in for the part of IOKit that lists and reads HID devices, inside a copy of an engine's
 * winebus.so and libSDL2: the Mac's real controllers are hidden from them, and one simulated one is
 * there instead. Everything else of IOKit is the real one (re-exported). In the folder $FAKE_PAD:
 *   pad.txt      vid|pid|version|transport|longest input report|product|manufacturer|serial
 *                (numbers in hexadecimal, the length in decimal; the transport as IOKit names it,
 *                or "Xbox 360" for a wired pad that speaks that protocol, which is no HID device)
 *   desc.bin     its report descriptor
 *   elements.txt a line for each of its inputs, usage page|usage|first bit in the report|bits|highest
 *                value, for a pad that SDL has no driver of its own for and reads input by input
 *   report.bin   the input report it sends now, with its number; read 125 times a second
 *   off          while there is a file with this name, the pad is switched off: not there at all
 *   log.txt      what the engine did with it: which path reads it, and every report written to it
 *
 * A Switch Pro Controller answers what SDL asks when it opens one (its kind, its calibration), as
 * the real one does; until then SDL would not take it. The others need no answers.
 *
 * clang -dynamiclib -arch arm64 -arch x86_64 -install_name @loader_path/libFakePad.dylib
 *       -Wl,-reexport_framework,IOKit -framework CoreFoundation */
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/hid/IOHIDManager.h>
#include <IOKit/hid/IOHIDKeys.h>
#include <IOKit/IOCFPlugIn.h>
#include <IOKit/usb/IOUSBLib.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* The pad's place in the I/O registry: its HID service, and over USB the interface and device above. */
#define SERVICE   0x0fad0001u
#define INTERFACE 0x0fad0002u
#define DEVICE    0x0fad0003u
#define SERVICES  0x0fad0004u   /* iterators: the services that match, the device's interfaces */
#define CHILDREN  0x0fad0005u
#define IS_OURS(object) (((object) & 0xfffffff0u) == 0x0fad0000u)

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static CFMutableDictionaryRef properties;
static CFMutableArrayRef device;     /* what callers get as the IOHIDDeviceRef */
static int vid, pid, version, is_usb, is_xbox_360;
static char product[128], maker[128], serial[128];

static FILE *open_file(const char *name, const char *mode)
{
    const char *folder = getenv("FAKE_PAD");
    char path[1200];

    snprintf(path, sizeof(path), "%s/%s", folder ? folder : "/nonexistent", name);
    return fopen(path, mode);
}

/* Not for a pad that speaks the Xbox 360 protocol: that one is always there. */
static int is_on(void)
{
    FILE *file = open_file("off", "r");

    if (file) fclose(file);
    return !file;
}

static void say(const char *format, ...)
{
    char line[600];
    va_list args;
    FILE *file;

    va_start(args, format);
    vsnprintf(line, sizeof(line), format, args);
    va_end(args);
    if (!(file = open_file("log.txt", "a"))) return;
    fprintf(file, "%s\n", line);
    fclose(file);
}

static void *real(const char *name)
{
    static void *iokit;

    if (!iokit) iokit = dlopen("/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit", RTLD_NOW);
    return dlsym(iokit, name);
}

/* "SDL" or "raw": which of winebus's two paths a call or a callback belongs to. */
static const char *path_of(const void *address)
{
    Dl_info info;

    return dladdr(address, &info) && info.dli_fname && strstr(info.dli_fname, "SDL") ? "SDL" : "raw";
}

static void set_number(CFStringRef key, int value)
{
    CFNumberRef number = CFNumberCreate(NULL, kCFNumberIntType, &value);

    CFDictionarySetValue(properties, key, number);
    CFRelease(number);
}

static void set_text(CFStringRef key, const char *value)
{
    CFStringRef text = CFStringCreateWithCString(NULL, value, kCFStringEncodingUTF8);

    CFDictionarySetValue(properties, key, text);
    CFRelease(text);
}

static void load(void)
{
    static int done;
    char line[600] = "", transport[64] = "";
    unsigned char descriptor[4096];
    int longest = 64;
    CFDataRef data;
    size_t size;
    FILE *file;

    pthread_mutex_lock(&lock);
    if (done++) { pthread_mutex_unlock(&lock); return; }
    properties = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    device = CFArrayCreateMutable(NULL, 0, &kCFTypeArrayCallBacks);
    if ((file = open_file("pad.txt", "r")))
    {
        if (fgets(line, sizeof(line), file))
            sscanf(line, "%x|%x|%x|%63[^|]|%d|%127[^|]|%127[^|]|%127[^|\n]", &vid, &pid, &version, transport, &longest, product, maker, serial);
        fclose(file);
    }
    is_usb = !strcmp(transport, "USB");
    is_xbox_360 = !strcmp(transport, "Xbox 360");
    set_number(CFSTR(kIOHIDVendorIDKey), vid);
    set_number(CFSTR(kIOHIDProductIDKey), pid);
    set_number(CFSTR(kIOHIDVersionNumberKey), version);
    set_number(CFSTR(kIOHIDLocationIDKey), 0x00100000);
    set_text(CFSTR(kIOHIDTransportKey), transport);
    set_text(CFSTR(kIOHIDProductKey), product);
    set_text(CFSTR(kIOHIDManufacturerKey), maker);
    set_text(CFSTR(kIOHIDSerialNumberKey), serial);
    set_number(CFSTR(kIOHIDPrimaryUsagePageKey), kHIDPage_GenericDesktop);
    set_number(CFSTR(kIOHIDPrimaryUsageKey), kHIDUsage_GD_GamePad);
    set_number(CFSTR(kIOHIDDeviceUsagePageKey), kHIDPage_GenericDesktop);
    set_number(CFSTR(kIOHIDDeviceUsageKey), kHIDUsage_GD_GamePad);
    set_number(CFSTR(kIOHIDMaxInputReportSizeKey), longest);
    set_number(CFSTR(kIOHIDMaxOutputReportSizeKey), 547);
    set_number(CFSTR(kIOHIDMaxFeatureReportSizeKey), 547);
    /* a wired pad's USB interface: HID, or the Xbox 360 protocol */
    set_number(CFSTR("bInterfaceClass"), is_xbox_360 ? 255 : 3);
    set_number(CFSTR("bInterfaceSubClass"), is_xbox_360 ? 93 : 0);
    set_number(CFSTR("bInterfaceProtocol"), is_xbox_360 ? 1 : 0);
    set_number(CFSTR("bInterfaceNumber"), 3);
    if ((file = open_file("desc.bin", "rb")))
    {
        size = fread(descriptor, 1, sizeof(descriptor), file);
        fclose(file);
        data = CFDataCreate(NULL, descriptor, size);
        CFDictionarySetValue(properties, CFSTR(kIOHIDReportDescriptorKey), data);
        CFRelease(data);
    }
    pthread_mutex_unlock(&lock);
}

/* ---- run loop sources signalled from a thread, as IOKit's are from its port: both of winebus's loops
 * return only when a source fired, not for a timer ---- */
struct pulse { CFRunLoopRef loop; CFRunLoopSourceRef source; useconds_t first, every; };

static void *pulse_thread(void *arg)
{
    struct pulse *pulse = arg;

    usleep(pulse->first);
    do
    {
        CFRunLoopSourceSignal(pulse->source);
        CFRunLoopWakeUp(pulse->loop);
        if (pulse->every) usleep(pulse->every);
    } while (pulse->every);
    return NULL;
}

static void start_pulse(CFRunLoopRef loop, CFStringRef mode, void (*perform)(void *), void *info, useconds_t first, useconds_t every)
{
    CFRunLoopSourceContext context = {.info = info, .perform = perform};
    struct pulse *pulse = malloc(sizeof(*pulse));
    pthread_t thread;

    pulse->loop = (CFRunLoopRef)CFRetain(loop);
    pulse->source = CFRunLoopSourceCreate(NULL, 0, &context);
    pulse->first = first;
    pulse->every = every;
    CFRunLoopAddSource(loop, pulse->source, mode);
    pthread_create(&thread, NULL, pulse_thread, pulse);
    pthread_detach(thread);
}

/* ---- the manager ---- */
static struct manager { IOHIDDeviceCallback matched, removed; void *context, *removed_context; CFMutableDictionaryRef object; int knows; } managers[16];

static struct manager *find_manager(IOHIDManagerRef object)
{
    for (int i = 0; i < 16; i++) if ((void *)managers[i].object == (void *)object) return &managers[i];
    return NULL;
}

/* Twenty times a second: has the pad been switched on or off since this manager was last told? */
static void tell_of_pad(void *info)
{
    struct manager *manager = info;
    int on = is_on() && !is_xbox_360;

    if (on == manager->knows) return;
    manager->knows = on;
    if (on && manager->matched) manager->matched(manager->context, kIOReturnSuccess, manager->object, (IOHIDDeviceRef)device);
    if (!on && manager->removed) manager->removed(manager->removed_context, kIOReturnSuccess, manager->object, (IOHIDDeviceRef)device);
}

IOHIDManagerRef IOHIDManagerCreate(CFAllocatorRef allocator, IOOptionBits options)
{
    load();
    for (int i = 0; i < 16; i++) if (!managers[i].object)
    {
        managers[i].object = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
        CFRetain(managers[i].object);
        return (IOHIDManagerRef)managers[i].object;
    }
    return NULL;
}
IOReturn IOHIDManagerOpen(IOHIDManagerRef manager, IOOptionBits options) { return kIOReturnSuccess; }
IOReturn IOHIDManagerClose(IOHIDManagerRef manager, IOOptionBits options) { return kIOReturnSuccess; }
void IOHIDManagerSetDeviceMatching(IOHIDManagerRef manager, CFDictionaryRef matching) {}
void IOHIDManagerSetDeviceMatchingMultiple(IOHIDManagerRef manager, CFArrayRef matching) {}
void IOHIDManagerUnscheduleFromRunLoop(IOHIDManagerRef manager, CFRunLoopRef loop, CFStringRef mode) {}
void IOHIDManagerRegisterDeviceMatchingCallback(IOHIDManagerRef object, IOHIDDeviceCallback callback, void *context)
{
    struct manager *manager = find_manager(object);

    if (manager) { manager->matched = callback; manager->context = context; }
}
void IOHIDManagerRegisterDeviceRemovalCallback(IOHIDManagerRef object, IOHIDDeviceCallback callback, void *context)
{
    struct manager *manager = find_manager(object);

    if (manager) { manager->removed = callback; manager->removed_context = context; }
}
void IOHIDManagerScheduleWithRunLoop(IOHIDManagerRef manager, CFRunLoopRef loop, CFStringRef mode)
{
    start_pulse(loop, mode, tell_of_pad, find_manager(manager), 20000, 50000);
}
CFSetRef IOHIDManagerCopyDevices(IOHIDManagerRef manager)
{
    const void *one[1] = {device};

    load();
    return CFSetCreate(NULL, one, is_on() && !is_xbox_360, &kCFTypeSetCallBacks);
}
/* SDL waits for the real IOKit to tell it of a new device, and that can't know this one. Without a port to
 * hear it on, SDL looks for itself, every three seconds. */
IONotificationPortRef IONotificationPortCreate(mach_port_t port)
{
    IONotificationPortRef (*next)(mach_port_t) = real("IONotificationPortCreate");

    return strcmp(path_of(__builtin_return_address(0)), "SDL") ? next(port) : NULL;
}

/* ---- a Switch Pro Controller's answers ---- */
#define ANSWER 49
static unsigned char answers[16][ANSWER];
static unsigned int answers_asked, answers_given;

/* A report SDL wrote: 1, a counter, 8 bytes of rumble, then a question and what it is about. */
static void ask_switch_pro(const uint8_t *report, CFIndex size)
{
    /* The memory with the sticks' calibration: how far from the middle they go, and the middle, in
     * twelve bits each; the right stick has the same numbers in another order. */
    static const unsigned char calibration[18] = {0x00, 0x06, 0x60, 0x00, 0x08, 0x80, 0x00, 0x06, 0x60,
                                                  0x00, 0x08, 0x80, 0x00, 0x06, 0x60, 0x00, 0x06, 0x60};
    unsigned char *answer;
    unsigned int address;

    if (vid != 0x057e || pid != 0x2009 || size < 11 || report[0] != 1) return;
    pthread_mutex_lock(&lock);
    answer = answers[answers_asked++ % 16];
    memset(answer, 0, ANSWER);
    answer[0] = 0x21;
    answer[2] = 0x8e;                 /* battery full */
    answer[13] = 0x80;                /* understood */
    answer[14] = report[10];
    switch (report[10])
    {
    case 0x02:                        /* its kind: a Pro Controller, and its Bluetooth address */
        answer[13] = 0x82;
        memcpy(answer + 15, "\x04\x21\x03\x02\xa1\xb2\xc3\xd4\xe5\xf8\x01\x01", 12);
        break;
    case 0x10:                        /* read memory: address and length */
        answer[13] = 0x90;
        if (size < 16) break;
        memcpy(answer + 15, report + 11, 5);
        address = report[11] | report[12] << 8;
        if (address == 0x603d) memcpy(answer + 20, calibration, sizeof(calibration));
        else memset(answer + 20, 0xff, 29);   /* never written: no calibration of the player's own */
        break;
    }
    pthread_mutex_unlock(&lock);
}

/* ---- the pad ---- */
static struct reader { IOHIDReportCallback callback; void *context; uint8_t *buffer; CFIndex size; } readers[2];   /* raw, SDL */
static struct { IOHIDCallback callback; void *context; } removals[2];

CFTypeRef IOHIDDeviceGetProperty(IOHIDDeviceRef object, CFStringRef key) { load(); return CFDictionaryGetValue(properties, key); }
Boolean IOHIDDeviceConformsTo(IOHIDDeviceRef object, uint32_t page, uint32_t usage)
{
    return page == kHIDPage_GenericDesktop && usage == kHIDUsage_GD_GamePad;
}
io_service_t IOHIDDeviceGetService(IOHIDDeviceRef object) { return SERVICE; }
IOReturn IOHIDDeviceOpen(IOHIDDeviceRef object, IOOptionBits options) { return kIOReturnSuccess; }
IOReturn IOHIDDeviceClose(IOHIDDeviceRef object, IOOptionBits options) { return kIOReturnSuccess; }
void IOHIDDeviceUnscheduleFromRunLoop(IOHIDDeviceRef object, CFRunLoopRef loop, CFStringRef mode) {}
IOReturn IOHIDDeviceGetReport(IOHIDDeviceRef object, IOHIDReportType type, CFIndex number, uint8_t *report, CFIndex *size) { return kIOReturnUnsupported; }

IOReturn IOHIDDeviceSetReport(IOHIDDeviceRef object, IOHIDReportType type, CFIndex number, const uint8_t *report, CFIndex size)
{
    char bytes[3 * 20 + 1] = "";

    for (int i = 0; i < size && i < 20; i++) sprintf(bytes + 3 * i, " %02x", report[i]);
    say("%s wrote report %ld, %ld bytes:%s", path_of(__builtin_return_address(0)), (long)number, (long)size, bytes);
    if (type == kIOHIDReportTypeOutput) ask_switch_pro(report, size);
    return kIOReturnSuccess;
}

void IOHIDDeviceRegisterInputReportCallback(IOHIDDeviceRef object, uint8_t *buffer, CFIndex size, IOHIDReportCallback callback, void *context)
{
    const char *path = path_of(__builtin_return_address(0));

    pthread_mutex_lock(&lock);
    readers[!strcmp(path, "SDL")] = (struct reader){callback, context, buffer, size};
    pthread_mutex_unlock(&lock);
    say("%s %s reading", path, callback ? "starts" : "stops");
}

void IOHIDDeviceRegisterRemovalCallback(IOHIDDeviceRef object, IOHIDCallback callback, void *context)
{
    int sdl = !strcmp(path_of(__builtin_return_address(0)), "SDL");

    pthread_mutex_lock(&lock);
    removals[sdl].callback = callback;
    removals[sdl].context = context;
    pthread_mutex_unlock(&lock);
}

static size_t report_now(unsigned char *report, size_t room)
{
    FILE *file = open_file("report.bin", "rb");
    size_t size = file ? fread(report, 1, room, file) : 0;

    if (file) fclose(file);
    return size;
}

/* ---- the pad input by input, as SDL's IOKit driver reads one. An element is its number in the list, and a
 * value the number itself: SDL only passes them back. ---- */
static struct element { int page, usage, bit, bits, highest; } elements[64];

static CFNumberRef number_object(int value) { return CFNumberCreate(NULL, kCFNumberIntType, &value); }
static int number_in(const void *object)
{
    int value = 0;

    CFNumberGetValue(object, kCFNumberIntType, &value);
    return value;
}
static const struct element *element_of(IOHIDElementRef object) { return &elements[number_in(object)]; }

CFArrayRef IOHIDDeviceCopyMatchingElements(IOHIDDeviceRef object, CFDictionaryRef matching, IOOptionBits options)
{
    FILE *file = open_file("elements.txt", "r");
    CFMutableArrayRef list;
    struct element *element = elements;

    if (!file) return NULL;
    list = CFArrayCreateMutable(NULL, 0, &kCFTypeArrayCallBacks);
    while (element < elements + 64 && fscanf(file, "%x|%x|%d|%d|%d\n", &element->page, &element->usage, &element->bit, &element->bits, &element->highest) == 5)
    {
        CFNumberRef number = number_object(element++ - elements);

        CFArrayAppendValue(list, number);
        CFRelease(number);
    }
    fclose(file);
    say("%s reads its inputs one by one", path_of(__builtin_return_address(0)));
    return list;
}
CFTypeID IOHIDElementGetTypeID(void) { return CFNumberGetTypeID(); }
IOHIDElementType IOHIDElementGetType(IOHIDElementRef object)
{
    return element_of(object)->page == kHIDPage_Button ? kIOHIDElementTypeInput_Button : kIOHIDElementTypeInput_Misc;
}
uint32_t IOHIDElementGetUsagePage(IOHIDElementRef object) { return element_of(object)->page; }
uint32_t IOHIDElementGetUsage(IOHIDElementRef object) { return element_of(object)->usage; }
IOHIDElementCookie IOHIDElementGetCookie(IOHIDElementRef object) { return number_in(object) + 1; }
CFIndex IOHIDElementGetLogicalMin(IOHIDElementRef object) { return 0; }
CFIndex IOHIDElementGetLogicalMax(IOHIDElementRef object) { return element_of(object)->highest; }
CFArrayRef IOHIDElementGetChildren(IOHIDElementRef object) { return NULL; }
CFIndex IOHIDValueGetIntegerValue(IOHIDValueRef value) { return number_in(value); }

IOReturn IOHIDDeviceGetValue(IOHIDDeviceRef object, IOHIDElementRef element, IOHIDValueRef *value)
{
    static CFNumberRef values[256];
    const struct element *input = element_of(element);
    unsigned char report[64] = {0};
    int found;

    if (!is_on() || !report_now(report, sizeof(report))) return kIOReturnNoDevice;
    found = (report[input->bit / 8] | report[input->bit / 8 + 1] << 8) >> input->bit % 8 & ((1 << input->bits) - 1) & 255;
    if (!values[found]) values[found] = number_object(found);
    *value = (IOHIDValueRef)values[found];
    return kIOReturnSuccess;
}

static void send_report(void *info)
{
    struct reader *place = info, reader;
    IOHIDCallback removed = NULL;
    void *removed_context = NULL;
    unsigned char report[1024];
    size_t size = 0;
    int on = is_on();

    pthread_mutex_lock(&lock);
    reader = *place;
    if (!on)
    {
        removed = removals[place - readers].callback;
        removed_context = removals[place - readers].context;
        removals[place - readers].callback = NULL;
    }
    if (reader.callback && place == &readers[1] && answers_given != answers_asked)
        memcpy(report, answers[answers_given++ % 16], size = ANSWER);
    pthread_mutex_unlock(&lock);
    if (removed) removed(removed_context, kIOReturnSuccess, (void *)device);
    if (!reader.callback || !on) return;
    if (!size && !(size = report_now(report, sizeof(report)))) return;
    if ((CFIndex)size > reader.size) size = reader.size;
    memcpy(reader.buffer, report, size);
    reader.callback(reader.context, kIOReturnSuccess, (void *)device, kIOHIDReportTypeInput, report[0], reader.buffer, size);
}

void IOHIDDeviceScheduleWithRunLoop(IOHIDDeviceRef object, CFRunLoopRef loop, CFStringRef mode)
{
    start_pulse(loop, mode, send_report, &readers[!strcmp(path_of(__builtin_return_address(0)), "SDL")], 10000, 8000);
}

/* ---- the I/O registry, where winebus looks a pad up by its numbers and finds its USB interface ---- */
static int services_left, children_left;

kern_return_t IOServiceGetMatchingServices(mach_port_t port, CFDictionaryRef matching, io_iterator_t *iterator)
{
    kern_return_t (*next)(mach_port_t, CFDictionaryRef, io_iterator_t *) = real("IOServiceGetMatchingServices");
    CFTypeRef class = CFDictionaryGetValue(matching, CFSTR(kIOProviderClassKey)), vendor = CFDictionaryGetValue(matching, CFSTR(kIOHIDVendorIDKey)),
              product = CFDictionaryGetValue(matching, CFSTR(kIOHIDProductIDKey));

    load();
    if (!class || !vendor || !product || !CFEqual(class, CFSTR(kIOHIDDeviceKey))) return next(port, matching, iterator);
    services_left = is_on() && CFEqual(vendor, CFDictionaryGetValue(properties, CFSTR(kIOHIDVendorIDKey))) &&
                    CFEqual(product, CFDictionaryGetValue(properties, CFSTR(kIOHIDProductIDKey)));
    CFRelease(matching);
    *iterator = SERVICES;
    return KERN_SUCCESS;
}
io_object_t IOIteratorNext(io_iterator_t iterator)
{
    io_object_t (*next)(io_iterator_t) = real("IOIteratorNext");

    if (iterator == SERVICES) return services_left-- > 0 ? SERVICE : 0;
    if (iterator == CHILDREN) return children_left-- > 0 ? INTERFACE : 0;
    return next(iterator);
}
kern_return_t IOObjectRelease(io_object_t object)
{
    kern_return_t (*next)(io_object_t) = real("IOObjectRelease");

    return IS_OURS(object) ? KERN_SUCCESS : next(object);
}
boolean_t IOObjectConformsTo(io_object_t object, const io_name_t name)
{
    boolean_t (*next)(io_object_t, const io_name_t) = real("IOObjectConformsTo");

    if (IS_OURS(object)) return object == INTERFACE && !strcmp(name, "IOUSBHostInterface");
    return next(object, name);
}
boolean_t IOObjectIsEqualTo(io_object_t object, io_object_t other)
{
    boolean_t (*next)(io_object_t, io_object_t) = real("IOObjectIsEqualTo");

    return IS_OURS(object) || IS_OURS(other) ? object == other : next(object, other);
}
kern_return_t IORegistryEntryGetParentEntry(io_registry_entry_t entry, const io_name_t plane, io_registry_entry_t *parent)
{
    kern_return_t (*next)(io_registry_entry_t, const io_name_t, io_registry_entry_t *) = real("IORegistryEntryGetParentEntry");

    if (!IS_OURS(entry)) return next(entry, plane, parent);
    *parent = entry == SERVICE && is_usb ? INTERFACE : entry == INTERFACE ? DEVICE : 0;
    return *parent ? KERN_SUCCESS : kIOReturnNoDevice;
}
kern_return_t IORegistryEntryGetChildIterator(io_registry_entry_t entry, const io_name_t plane, io_iterator_t *iterator)
{
    kern_return_t (*next)(io_registry_entry_t, const io_name_t, io_iterator_t *) = real("IORegistryEntryGetChildIterator");

    if (entry != DEVICE) return next(entry, plane, iterator);
    children_left = 4;
    *iterator = CHILDREN;
    return KERN_SUCCESS;
}
kern_return_t IORegistryEntryCreateIterator(io_registry_entry_t entry, const io_name_t plane, IOOptionBits options, io_iterator_t *iterator)
{
    kern_return_t (*next)(io_registry_entry_t, const io_name_t, IOOptionBits, io_iterator_t *) = real("IORegistryEntryCreateIterator");

    if (entry != DEVICE) return next(entry, plane, options, iterator);
    children_left = 1;
    *iterator = CHILDREN;
    return KERN_SUCCESS;
}
CFTypeRef IORegistryEntryCreateCFProperty(io_registry_entry_t entry, CFStringRef key, CFAllocatorRef allocator, IOOptionBits options)
{
    CFTypeRef (*next)(io_registry_entry_t, CFStringRef, CFAllocatorRef, IOOptionBits) = real("IORegistryEntryCreateCFProperty"), value;

    if (!IS_OURS(entry)) return next(entry, key, allocator, options);
    value = CFDictionaryGetValue(properties, key);
    return value ? CFRetain(value) : NULL;
}

/* ---- a wired pad that speaks the Xbox 360 protocol: winebus's own driver (bus_xbox360.c) finds its USB
 * interface and reads the pad through IOKit's USB library ---- */
kern_return_t IOServiceAddMatchingNotification(IONotificationPortRef port, const io_name_t type, CFDictionaryRef matching,
                                               IOServiceMatchingCallback callback, void *context, io_iterator_t *iterator)
{
    kern_return_t (*next)(IONotificationPortRef, const io_name_t, CFDictionaryRef, IOServiceMatchingCallback, void *, io_iterator_t *) =
        real("IOServiceAddMatchingNotification");
    CFTypeRef class = CFDictionaryGetValue(matching, CFSTR(kIOProviderClassKey));

    load();
    if (!class || !CFEqual(class, CFSTR("IOUSBHostInterface"))) return next(port, type, matching, callback, context, iterator);
    CFRelease(matching);
    children_left = is_xbox_360;
    *iterator = CHILDREN;
    return KERN_SUCCESS;
}

static ULONG usb_retain(void *self) { return 1; }
static IOReturn usb_done(void *self) { return kIOReturnSuccess; }

static IOReturn usb_vendor(void *self, UInt16 *value) { *value = vid; return kIOReturnSuccess; }
static IOReturn usb_product(void *self, UInt16 *value) { *value = pid; return kIOReturnSuccess; }
static IOReturn usb_release(void *self, UInt16 *value) { *value = version; return kIOReturnSuccess; }
static IOReturn usb_location(void *self, UInt32 *value) { *value = 0x00100000; return kIOReturnSuccess; }
static IOReturn usb_maker_text(void *self, UInt8 *value) { *value = 1; return kIOReturnSuccess; }
static IOReturn usb_product_text(void *self, UInt8 *value) { *value = 2; return kIOReturnSuccess; }
static IOReturn usb_serial_text(void *self, UInt8 *value) { *value = 3; return kIOReturnSuccess; }
static IOReturn usb_text(void *self, IOUSBDevRequest *request)
{
    const char *text = (const char *[]){"", maker, product, serial}[request->wValue & 3];
    UInt16 *out = request->pData;
    int i;

    for (i = 0; text[i] && i < 60; i++) out[i + 1] = text[i];
    out[0] = 0x0300 | (2 * i + 2);
    request->wLenDone = 2 * i + 2;
    return kIOReturnSuccess;
}
static IOUSBDeviceInterface500 usb_device = {
    .AddRef = usb_retain, .Release = usb_retain, .GetDeviceVendor = usb_vendor, .GetDeviceProduct = usb_product, .GetDeviceReleaseNumber = usb_release,
    .GetLocationID = usb_location, .USBGetManufacturerStringIndex = usb_maker_text, .USBGetProductStringIndex = usb_product_text,
    .USBGetSerialNumberStringIndex = usb_serial_text, .DeviceRequest = usb_text,
}, *usb_device_pointer = &usb_device;

/* The read the driver has queued; the pad answers it with what it sends now. */
static struct { void *buffer; UInt32 size; IOAsyncCallback1 callback; void *context; } usb_read;

static void answer_read(void *info)
{
    unsigned char report[64];
    size_t size;

    if (!usb_read.callback || !(size = report_now(report, sizeof(report)))) return;
    if (size > usb_read.size) size = usb_read.size;
    memcpy(usb_read.buffer, report, size);
    usb_read.callback(usb_read.context, kIOReturnSuccess, (void *)size);   /* it queues the next one */
}
static CFRunLoopSourceRef usb_source;
static void start_answering(void *info, CFRunLoopRef loop, CFRunLoopMode mode)
{
    static struct pulse pulse;
    pthread_t thread;

    if (pulse.loop) return;
    pulse = (struct pulse){(CFRunLoopRef)CFRetain(loop), usb_source, 10000, 8000};
    pthread_create(&thread, NULL, pulse_thread, &pulse);
    pthread_detach(thread);
}
static IOReturn usb_make_source(void *self, CFRunLoopSourceRef *source)
{
    CFRunLoopSourceContext context = {.schedule = start_answering, .perform = answer_read};

    usb_source = CFRunLoopSourceCreate(NULL, 0, &context);
    *source = (CFRunLoopSourceRef)CFRetain(usb_source);
    return kIOReturnSuccess;
}
static IOReturn usb_endpoints(void *self, UInt8 *count) { *count = 2; return kIOReturnSuccess; }
static IOReturn usb_pipe(void *self, UInt8 pipe, UInt8 *direction, UInt8 *number, UInt8 *type, UInt16 *longest, UInt8 *interval)
{
    *direction = pipe == 1 ? kUSBIn : kUSBOut;
    *number = pipe;
    *type = kUSBInterrupt;
    *longest = 32;
    *interval = 4;
    return kIOReturnSuccess;
}
static IOReturn usb_control(void *self, UInt8 pipe, IOUSBDevRequestTO *request) { request->wLenDone = 0; return kIOReturnSuccess; }
static IOReturn usb_write(void *self, UInt8 pipe, void *buffer, UInt32 size, IOAsyncCallback1 callback, void *context) { return kIOReturnSuccess; }
static IOReturn usb_queue_read(void *self, UInt8 pipe, void *buffer, UInt32 size, IOAsyncCallback1 callback, void *context)
{
    usb_read.buffer = buffer;
    usb_read.size = size;
    usb_read.context = context;
    usb_read.callback = callback;
    return kIOReturnSuccess;
}
static IOUSBInterfaceInterface550 usb_interface = {
    .AddRef = usb_retain, .Release = usb_retain, .USBInterfaceOpen = usb_done, .USBInterfaceClose = usb_done, .GetNumEndpoints = usb_endpoints,
    .GetPipeProperties = usb_pipe, .CreateInterfaceAsyncEventSource = usb_make_source, .ControlRequestTO = usb_control,
    .WritePipeAsync = usb_write, .ReadPipeAsync = usb_queue_read,
}, *usb_interface_pointer = &usb_interface;

static HRESULT device_of(void *self, REFIID id, LPVOID *out) { *out = &usb_device_pointer; return 0; }
static HRESULT interface_of(void *self, REFIID id, LPVOID *out) { *out = &usb_interface_pointer; return 0; }
static IOCFPlugInInterface device_plugin = {.QueryInterface = device_of, .AddRef = usb_retain, .Release = usb_retain}, *device_plugin_pointer = &device_plugin;
static IOCFPlugInInterface interface_plugin = {.QueryInterface = interface_of, .AddRef = usb_retain, .Release = usb_retain},
                           *interface_plugin_pointer = &interface_plugin;

kern_return_t IOCreatePlugInInterfaceForService(io_service_t service, CFUUIDRef type, CFUUIDRef interface, IOCFPlugInInterface ***plugin, SInt32 *score)
{
    kern_return_t (*next)(io_service_t, CFUUIDRef, CFUUIDRef, IOCFPlugInInterface ***, SInt32 *) = real("IOCreatePlugInInterfaceForService");

    if (!IS_OURS(service)) return next(service, type, interface, plugin, score);
    *plugin = service == DEVICE ? &device_plugin_pointer : &interface_plugin_pointer;
    return KERN_SUCCESS;
}
