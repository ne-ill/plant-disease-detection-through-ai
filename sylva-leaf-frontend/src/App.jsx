import { useState } from 'react'
import heroImg from './assets/hero.png'
import './App.css'

function App() {
  const [step, setStep] = useState('welcome')
  const [imageSrc, setImageSrc] = useState(null)
  const [result, setResult] = useState(null)
  const [loading, setLoading] = useState(false)

  const steps = {
    welcome: () => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Plant disease detection" />
          <h1>Sylva Leaf</h1>
          <p>Identify plant diseases from photos</p>
        </div>
        <div>
          <button className="btn-start" onClick={() => setStep('upload')}>
            Start Analysis
          </button>
        </div>
      </section>
    ),

    upload: () => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Upload plant photo" />
          <h1>Upload a Plant Photo</h1>
        </div>
        <div>
          <p>Choose a JPG, PNG, or WebP image of a plant leaf or whole plant</p>
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            onChange={e => {
              const file = e.target.files[0]
              if (file) {
                const reader = new FileReader()
                reader.onload = (e) => setImageSrc(e.target.result)
                reader.readAsDataURL(file)
              }
            }}
          />
          <button className="btn-back" onClick={() => setStep('welcome')}>
            Back
          </button>
        </div>
      </section>
    ),

    analyzing: () => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Analyzing..." />
          <h1>Analyzing</h1>
        </div>
        <div>
          <p>Analyzing your plant image...</p>
          <div className="spinner"></div>
        </div>
      </section>
    ),

    result: (data) => (
      <section id="center">
        <div className="hero">
          <img src={heroImg} className="base" width="170" height="179" alt="Result" />
          <h1>Analysis Result</h1>
        </div>
        <div>
          {data && (
            <div className="result-card">
              <h2>Plant: {data.plant || 'Unknown'}</h2>
              <div className="disease-info">
                <div>
                  <strong>Disease:</strong> {data.disease || 'Unknown'}
                  <span className="severity">{data.severity || 'Unknown'}</span>
                </div>
                <div>
                  <strong>Cause:</strong> {data.cause || 'No cause detected'}
                </div>
              </div>
              <div className="treatments">
                <h3>Organic Treatments:</h3>
                <ul>
                  {data.organic && data.organic.length > 0 ? (
                    data.organic.map((t, i) => <li key={i}>{t}</li>) : (
                      <li>None detected</li>
                    )
                  ) : (
                    <li>None detected</li>
                  )}
                </ul>
                <h3>Chemical Treatments:</h3>
                <ul>
                  {data.chemical && data.chemical.length > 0 ? (
                    data.chemical.map((t, i) => <li key={i}>{t}</li>) : (
                      <li>None detected</li>
                    )
                  ) : (
                    <li>None detected</li>
                  )}
                </ul>
                <h3>Prevention Tips:</h3>
                <ul>
                  {data.prevention && data.prevention.length > 0 ? (
                    data.prevention.map((t, i) => <li key={i}>{t}</li>) : (
                      <li>None detected</li>
                    )
                  ) : (
                    <li>None detected</li>
                  )}
                </ul>
              </div>
            </div>
          )}
          <button className="btn-restart" onClick={() => setStep('welcome')}>
            Analyze Another
          </button>
          <button className="btn-back" onClick={() => setStep('welcome')}>
            Back
          </button>
        </div>
      </section>
    ),
  }

  if (!imageSrc && step !== 'welcome') {
    return steps.welcome()
  }

  return steps[step] ? steps[step](result) : null
}

export default App