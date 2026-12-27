// View-only helper. stdin is a sequence of big-endian width, height and RGB.
// stdout contains only fixed-size presentation receipts. No controller access.
#import <Cocoa/Cocoa.h>
#import <CommonCrypto/CommonDigest.h>
#include <fcntl.h>
#include <unistd.h>

@interface SnapshotPanel : NSPanel
- (BOOL)filtersInput:(NSEvent *)event;
@end
@implementation SnapshotPanel
- (BOOL)canBecomeKeyWindow { return NO; }
- (BOOL)canBecomeMainWindow { return NO; }
- (BOOL)filtersInput:(NSEvent *)event {
    switch (event.type) {
        case NSEventTypeKeyDown: case NSEventTypeKeyUp: case NSEventTypeFlagsChanged:
        case NSEventTypeScrollWheel: case NSEventTypeMouseMoved:
            return YES;
        case NSEventTypeLeftMouseDown: case NSEventTypeRightMouseDown: case NSEventTypeOtherMouseDown:
            // Leave the title bar and window controls to AppKit.
            return NSPointInRect([self.contentView convertPoint:event.locationInWindow fromView:nil],
                                 self.contentView.bounds);
        default:
            return NO;
    }
}
- (void)sendEvent:(NSEvent *)event {
    if (![self filtersInput:event]) [super sendEvent:event];
}
@end

@interface Pixels : NSView
@property(strong) NSBitmapImageRep *bitmap;
@property(weak) NSBitmapImageRep *drawn;
@end
@implementation Pixels
- (BOOL)isOpaque { return YES; }
- (BOOL)acceptsFirstResponder { return NO; }
- (void)drawRect:(NSRect)rect {
    [[NSColor blackColor] setFill];
    NSRectFill(self.bounds);
    NSBitmapImageRep *b = self.bitmap;
    if (!b) return;
    CGFloat scale = MIN(NSWidth(self.bounds)/b.pixelsWide, NSHeight(self.bounds)/b.pixelsHigh);
    NSSize size = NSMakeSize(scale*b.pixelsWide, scale*b.pixelsHigh);
    NSRect dest = NSMakeRect(NSMidX(self.bounds)-size.width/2, NSMidY(self.bounds)-size.height/2,
                             size.width, size.height);
    NSGraphicsContext.currentContext.imageInterpolation = NSImageInterpolationNone;
    self.drawn = [b drawInRect:dest] ? b : nil;
}
@end

// Only query this process's own window number. No screen recording.
static BOOL displayed(SnapshotPanel *panel) {
    if (!panel.visible || !panel.screen || panel.miniaturized || panel.keyWindow ||
        panel.mainWindow || panel.windowNumber <= 0 ||
        !NSIntersectsRect(panel.frame, panel.screen.visibleFrame)) return NO;
    NSArray *windows = CFBridgingRelease(CGWindowListCopyWindowInfo(
        kCGWindowListOptionIncludingWindow, (CGWindowID)panel.windowNumber));
    NSDictionary *entry = windows.firstObject;
    return [entry[(__bridge NSString *)kCGWindowIsOnscreen] boolValue] &&
           [entry[(__bridge NSString *)kCGWindowOwnerPID] intValue] == getpid();
}

// WindowServer can publish the window one or more run-loop turns after orderFront.
static void confirm(SnapshotPanel *panel, Pixels *view, uint32_t w, uint32_t h, int remaining) {
    if (view.drawn != view.bitmap || !displayed(panel)) {
        if (!remaining) exit(4);
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 20*NSEC_PER_MSEC),
                       dispatch_get_main_queue(), ^{
            confirm(panel, view, w, h, remaining-1);
        });
        return;
    }
    // Acknowledge the view's backing pixels, not the input buffer.
    uint32_t header[] = { htonl((uint32_t)panel.windowNumber), htonl(w), htonl(h) };
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(view.bitmap.bitmapData, 3*w*h, digest);
    if (write(STDOUT_FILENO, header, sizeof(header)) != sizeof(header) ||
        write(STDOUT_FILENO, digest, sizeof(digest)) != sizeof(digest)) exit(5);
}

static void present(SnapshotPanel *panel, Pixels *view, uint32_t w, uint32_t h, const void *rgb) {
    NSBitmapImageRep *b = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
        pixelsWide:w pixelsHigh:h bitsPerSample:8 samplesPerPixel:3 hasAlpha:NO
        isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:3*w bitsPerPixel:24];
    if (!b || !b.bitmapData || b.bytesPerRow != 3*w) exit(3);
    memcpy(b.bitmapData, rgb, 3*w*h);
    view.bitmap = b;
    if (!panel.visible) [panel orderFrontRegardless];
    [view setNeedsDisplay:YES];
    [panel displayIfNeeded];
    confirm(panel, view, w, h, 20);
}

int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        if (![NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory] || !NSScreen.mainScreen) return 2;
        SnapshotPanel *panel = [[SnapshotPanel alloc] initWithContentRect:NSMakeRect(0, 0, 640, 400)
            styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                      NSWindowStyleMaskResizable | NSWindowStyleMaskNonactivatingPanel
            backing:NSBackingStoreBuffered defer:NO];
        panel.animationBehavior = NSWindowAnimationBehaviorNone;
        panel.releasedWhenClosed = NO;
        panel.hidesOnDeactivate = NO;
        panel.title = @"fDisBull · QEMU DOS · Last stopped capture · View only";
        Pixels *view = [[Pixels alloc] initWithFrame:panel.contentView.bounds];
        panel.contentView = view;
        [panel center];
        [NSNotificationCenter.defaultCenter addObserverForName:NSWindowWillCloseNotification
            object:panel queue:nil usingBlock:^(NSNotification * __unused note) { exit(0); }];
        if (fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK) < 0) return 3;
        NSMutableData *buffer = [NSMutableData data];
        dispatch_source_t source = dispatch_source_create(DISPATCH_SOURCE_TYPE_READ, STDIN_FILENO,
                                                           0, dispatch_get_main_queue());
        dispatch_source_set_event_handler(source, ^{
            @autoreleasepool {
                uint8_t chunk[32768];
                ssize_t n = read(STDIN_FILENO, chunk, sizeof(chunk));
                if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
                if (n <= 0) exit(n == 0 ? 0 : 3);
                [buffer appendBytes:chunk length:n];
                if (buffer.length < 8) return;
                uint32_t fields[2];
                [buffer getBytes:fields length:sizeof(fields)];
                uint32_t w = ntohl(fields[0]), h = ntohl(fields[1]);
                if (!w || !h || w > 8192 || h > 8192 || 3*w*h > 64*1024*1024) exit(3);
                if (buffer.length < 8 + 3*w*h) return;
                if (buffer.length != 8 + 3*w*h) exit(3);
                present(panel, view, w, h, (const uint8_t *)buffer.bytes + 8);
                buffer.length = 0;
            }
        });
        dispatch_resume(source);
        [NSApp run];
        dispatch_source_cancel(source);
    }
    return 0;
}
