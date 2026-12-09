namespace cAlgo.Plugins;

// The account types offered in the Parameters box (see config.json).
public enum FtmoAccountType
{
    OneStepChallenge,
    OneStepFunded
}

// How much the plugin writes to its log.
public enum FtmoLogLevel
{
    Error,
    Warning,
    Info,
    Debug
}

// A loss limit reached inside FTMO's news window.
public enum FtmoNewsLossAction
{
    Wait,
    Close
}

public partial class FTMOGuardian : Plugin
{
}
