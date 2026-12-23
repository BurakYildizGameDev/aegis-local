#import <UIKit/UIKit.h>
@interface D : UIResponder <UIApplicationDelegate>
@property(nonatomic, strong) UIWindow *window;
@end
@implementation D
- (void)donma { [NSThread sleepForTimeInterval:3000]; }
- (void)at { [@[] objectAtIndex:3]; }
- (BOOL)application:(UIApplication *)a didFinishLaunchingWithOptions:(NSDictionary *)o {
    self.window = [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
    self.window.rootViewController = [UIViewController new];
    [self.window makeKeyAndVisible];
    if (getenv("DON")) [self performSelector:@selector(donma) withObject:nil afterDelay:2];
    if (getenv("AT")) [self performSelector:@selector(at) withObject:nil afterDelay:2];
    return YES;
}
@end
int main(int c, char *v[]) { @autoreleasepool { return UIApplicationMain(c, v, nil, @"D"); } }
